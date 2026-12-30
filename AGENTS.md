# AGENTS.md

Canonical instructions for AI coding agents working in Row-Bot. Keep this file
concise, concrete, and aligned with `scripts/run_test_matrix.py`.

## Project Identity

Row-Bot is a local-first desktop AI assistant with provider-aware agent
runtimes, tools, workflows, durable memory/knowledge graph data, MCP, plugins,
skills, channels, voice, Developer Studio, Designer Studio, and platform
installers.

Priorities, in order:

1. Protect local user data, secrets, and local-first defaults.
2. Avoid surprise network calls, provider calls, or real channel messages.
3. Preserve approval gates and graceful recovery for destructive actions.
4. Add deterministic tests for changed behavior.
5. Keep Windows and macOS first-class; keep Linux browser/server mode healthy.

## Ground Rules

- Do not add Row-Bot first-party analytics or hidden phone-home behavior.
  The only first-party telemetry is the install count (N6): its fixed payload,
  on by default, documented on the privacy page and in the release notes, and
  off in one click in Settings › System › Privacy or with
  `ROW_BOT_INSTALL_COUNT=0`. Anything more needs the owner's review. A
  third-party dependency with telemetry may be used only when its
  behavior is reviewed, documented, disclosed before installation or first
  execution, and accepted by the user. Never describe third-party telemetry
  as Row-Bot telemetry, and never allow dependency telemetry to include
  Row-Bot prompts, files, memories, secrets, screenshots, tool arguments, or
  channel content. Two reviewed, opt-in exceptions are currently approved:
  the Cua Driver integration, telemetry switched off by Row-Bot
  (`CUA_DRIVER_RS_TELEMETRY_ENABLED=false` and `DO_NOT_TRACK=1` always in its
  environment), and the Learning (preview) training engine,
  installed only after the download ask, with every library's usage reporting
  switched off and a network guard (`docs/LEARNING_ENGINE_TELEMETRY.md`).
  Future dependencies require a separate review.
- Do not commit secrets, API keys, provider tokens, private local paths, or real
  user data in code, tests, docs, fixtures, snapshots, or logs.
- Do not make default tests depend on live providers, live MCP servers, real
  messaging channels, real network availability, or a specific local Ollama
  model. Mark those tests `live_provider` or `e2e`.
- Do not add test files to the `tests/` root; put them in the lane and area
  they cover (see Where To Put Tests).
- Do not edit `requirements.txt` by hand. It is generated from `uv.lock`.
- Do not add runtime implementation code to root wrappers such as `app.py` or
  `launcher.py`; application code belongs under `src/row_bot/`.
- Do not recursively delete ignored/generated directories such as `.tmp/`,
  `.testtmp/`, `dist/`, or `installer/build/` unless explicitly asked.
- Keep changes scoped. Avoid unrelated refactors, reformatting, and metadata
  churn.

## Repository Map

- `src/row_bot/providers/`: provider config, catalogs, readiness, selection,
  transports, and model routing.
- `src/row_bot/tools/`: agent tools, registry, media tools, shell/browser, MCP,
  Developer and Designer tools.
- `src/row_bot/tasks.py`: workflows, scheduling, approvals, delivery defaults,
  pipeline state, and run history.
- `src/row_bot/knowledge_graph.py`, `memory*.py`, `dream_cycle.py`,
  `wiki_vault.py`, `documents.py`: memory, recall, extraction, Dream Cycle,
  wiki vault, and document knowledge.
- `src/row_bot/channels/`: channel adapters, registry, auth, approvals, media,
  and tunnel helpers.
- `src/row_bot/mcp_client/`: MCP config, runtime, safety, requirements, and
  marketplace/client integration.
- `src/row_bot/developer/`: Developer Studio sandbox, runtime, import gate, Git
  helpers, inspector, and state.
- `src/row_bot/designer/`: Designer Studio state, export, templates, rendering,
  previews, thumbnails, and AI content.
- `src/row_bot/plugins/`, `skills_hub/`, `skills.py`: plugin and skill systems.
- `src/row_bot/proactive/`: Proactive Row-Bot: watchers, the moment store
  (`proactive.db`), the attention budget and timing, desktop context, feedback
  rules and the Activity log; its client API is `application/client_proactive.py`.
- `src/row_bot/learning/`: Learning (preview): the switch (`is_enabled`), versioned
  records, the `learning.db` store and blobs, scope (what may be recorded), capture
  (the seams' queue and writer, with redaction), the past-chat import, evaluation
  (replay, task packs in throwaway sandboxes, equal-budget arms), the sealed audit
  vault (only `evaluation` reads it) and the task packs. On by default for learning
  from the person's corrections; its experimental parts (practice, the quick
  question, the strategy trials) and the personal model are off until the person
  turns them on (O195). Turned off or paused, its seams cost one check, and it
  creates no file beyond its setting and imports nothing beyond the switch. Its
  surfaces live in `frontend/src/features/learning/`
  and `application/client_learning.py`. The training engine is its own locked project
  (`src/row_bot/learning_engine/`), downloaded only when the person agrees into the
  data folder's `runtimes/learning/`, never into Row-Bot's environment or installers.
- `src/row_bot/local_runtime/`: Run on this computer (E1): the pinned official
  llama.cpp builds and Qwen3.8/Qwen3.5 models, downloaded only after the person presses
  Download into the data folder's `runtimes/llamacpp/` and `local_models/`, and
  the loopback `llama-server` behind the `llamacpp` endpoint
  (`docs/LOCAL_RUNTIME.md`). It imports nothing from Learning.
- `src/row_bot/payments/`: Payments (preview, `ROW_BOT_PAYMENTS_PREVIEW=1` and the person's switch):
  the money model, `payments.db`, limits and allowances (`policy.py`), and the flow that never pays
  twice. Row-Bot holds no money or card numbers; every payment is the person's own call.
- `frontend/`: the React client (the only UI), served at `/app-v2/`.
- `src/row_bot/server.py` and `src/row_bot/app.py`: the FastAPI app, its
  routes, middleware and start-up sequence, run by uvicorn.
- `tests/contracts/`: fake adapter and interface contracts.
- `tests/subsystem/`: deterministic subsystem end-to-end tests with fakes.
- `tests/integration/`: deterministic cross-subsystem tests.
- `tests/e2e/`: opt-in live provider or real-service tests.
- `tests/fixtures/` and `tests/helpers/`: fakes, snapshot and subprocess helpers.
- `frontend/src/**/*.test.ts(x)` and `frontend/tests/browser/`: vitest and
  Playwright tests of the React client.
- `scripts/run_test_matrix.py`: local and CI test matrix source of truth.
- `installer/`, `.github/workflows/` and `.github/actions/`: packaging, CI,
  nightly, release, installer verification, live e2e, update manifest, and
  notarization flows, and the shared install smokes.

## Before Editing

1. Read the relevant source and nearby tests first.
2. Identify the subsystem owner and test lane before changing behavior.
3. Prefer existing helpers, fixtures, UI primitives, and local patterns.
4. Use structured parsers/APIs for structured data when reasonable.
5. Add or update focused tests for behavior changes.
6. Put tests where the subsystem's tests live (Where To Put Tests) and mark
   them `slow` or `platform` as Writing Tests describes.
7. Treat sandbox/import gates, shell execution, MCP safety, updater/installer
   flows, signing, and release workflows as security sensitive.

## Dependencies

`pyproject.toml` is canonical. `uv.lock` is the locked resolution.
`requirements.txt` is a generated installer export.

For dependency changes:

```powershell
uv lock
python scripts/export_locked_requirements.py
uv sync --locked --all-extras --group test
uv run python scripts/verify_runtime_dependencies.py all
uv run python scripts/run_test_matrix.py pr
```

For dependency verification only:

```powershell
uv lock --check
python scripts/export_locked_requirements.py --check
uv sync --locked --all-extras --group test
uv run python scripts/verify_runtime_dependencies.py all
```

Runtime extras are `voice`, `designer`, `browser`, `channels`, `mcp`,
`developer`, `local-embeddings`, and `media`; `all` is the normal development
and installer build set.

## Test Matrix

Use `scripts/run_test_matrix.py` as the executable source of truth; CI runs its
tiers.

- While iterating: focused `uv run python -m pytest <files>` and, for the
  client, `npm --prefix frontend test -- <files>` (paths relative to
  `frontend/`; `npm exec` would run vitest from the checkout root).
- Small focused change: `uv run python scripts/run_test_matrix.py fast`
  (static checks and contracts, under 2 minutes).
- The tests for what changed, by convention, with the quick checks CI runs over
  the whole tree (ruff safety, client-platform, the `platform` marker):
  `uv run python scripts/run_test_matrix.py changed --base origin/main`
- Before a pull request: `uv run python scripts/run_test_matrix.py pr`, the
  Linux PR lane in one command: `quality` (lock files, ruff safety and
  deserialization lint, dependency and client-platform checks),
  `client-foundation`, runtime dependencies, one deterministic pytest pass
  without the `slow` tests and the strict app smoke. It records no coverage;
  the nightly's Linux run does.
- OS-sensitive code: `uv run python scripts/run_test_matrix.py platform` (the
  `platform` tests and a launcher smoke) on your own OS; CI runs it on Windows
  (Python 3.13, as shipped) and macOS for every pull request.
- Browser: `uv run python scripts/run_test_matrix.py browser-smoke` (Chromium
  desktop; set `ROW_BOT_BROWSER_CHANNEL=msedge` to use an installed Edge) runs
  on every pull request; `browser-nightly` runs nightly; `browser-budgets`
  (performance budgets and Windows pixel baselines) needs a quiet local machine.
- A pull request that changes the client also runs up to two nightly specs that look for the words the changed
  files show (`scripts/browser_near_specs.py`; `changed` prints them). That job only warns, in its summary and on the
  spec's line, and is always green: read a warning before merging.
- Nightly (`.github/workflows/nightly.yml`): the whole deterministic suite with
  the slow tests on Linux (with coverage), Windows and macOS, the client's unit
  tests with the clock 7 and 60 days ahead (`client-ahead`), the browser
  nightly set at desktop and phone and a Linux package smoke; weekly,
  installer-verify on Windows and macOS and the browser smoke on Firefox and
  WebKit. Started by hand it runs everything unless told to leave a part out
  (`-f without_windows=true`, …; `docs/RELEASING.md`); a release counts only a
  whole run. Locally: `uv run python scripts/run_test_matrix.py nightly`.
- `tests/docs` and `tests/marketing` belong to `.github/workflows/docs.yml`
  (`run_test_matrix.py docs` locally).
- The published docs site in `docs/` (its `docs/`, `assets/`, `pagefind/`,
  `search/` and LLM exports) and the generated reference pages are rebuilt only
  when a release is prepared: `scripts/cut_release.py` runs
  `scripts/docs/publish.py`. Pull requests change the docs' sources in
  `docs-site/docs` and never rebuild or commit the built site. The landing page
  (the rest of `docs/`'s root) changes by hand, after a release, in a pull
  request labelled `landing`; the Docs workflow refuses any other change to it.
- The required check on `main` is `CI / ci-ok`. Never add Ollama or another
  live service to a deterministic lane.

Useful focused tiers: `quality`, `client-foundation`, `python`, `deterministic`,
`contracts`, `subsystem`, `installer-contracts`, `dependency-integrity`,
`app-smoke`, `docs`. CI splits the `python` and `browser-smoke` tiers across
jobs with `ROW_BOT_TEST_SHARD=k/N`.

## Where To Put Tests

- Providers/media routing, secrets and API keys: `tests/contracts/test_provider_contract.py`
  and `tests/subsystem/providers/`.
- Channels: `tests/contracts/test_channel_contract.py` and
  `tests/subsystem/channels/`.
- MCP: `tests/contracts/test_mcp_contract.py` and `tests/subsystem/mcp/`.
- Apps & Skills (catalogs, plans, access, the safe fetcher, apps in chats):
  `tests/subsystem/integrations/`.
- Agents, approvals, goals: `tests/subsystem/agents/`.
- Proactive Row-Bot (watchers, budget, timing, the restraint suite):
  `tests/subsystem/proactive/`.
- Workflows/tasks/approvals: `tests/subsystem/workflows/`.
- Memory, knowledge graph, wiki vault, documents, Dream Cycle:
  `tests/subsystem/knowledge_graph/`, `tests/subsystem/dream_cycle/`,
  `tests/integration/wiki_vault/`, and `tests/subsystem/regression/`.
  Memory tool behavior also has deterministic coverage in
  `tests/subsystem/tools/`.
- Developer Studio: `tests/subsystem/developer/`.
- Designer: `tests/subsystem/designer/` and `tests/snapshots/`.
- Plugins: `tests/contracts/plugins/` and `tests/subsystem/plugins/`.
- Learning: `tests/contracts/learning/test_learning_contract.py`,
  `tests/subsystem/learning/` and `tests/integration/learning/`; Learning-off
  inertness stays in the pull request lane.
- App start-up, server and native host: `tests/subsystem/client_host/`; the
  React client's API: `tests/subsystem/client_protocol/`.
- Installer, CLI, packaging, updater, GitHub workflow contracts:
  `tests/subsystem/installer/`, `tests/subsystem/updater/`, and
  `tests/contracts/installers/`.
- React client: vitest next to the component; browser specs in
  `frontend/tests/browser/`.
- Payments: `tests/subsystem/payments/` (fake providers in `tests/fixtures/payments.py`; never real
  money).
- Live providers, real MCP, real channels, real network: `tests/e2e/` with
  `live_provider` or `e2e` markers.

## Writing Tests

- Test behaviour through public functions, HTTP APIs or rendered UI. Do not
  assert on source text, private constants, imports, or copy that is not a
  user-facing safety contract, and do not add tests that police test
  bookkeeping.
- Use `tmp_path`, `monkeypatch`, and isolated `ROW_BOT_DATA_DIR`. A test that
  needs modules re-bound to a fresh data folder uses the `reload_for_data_dir`
  fixture, which restores them afterwards; never pop modules by hand.
- Reuse `tests/fixtures/` and `tests/helpers/` before inventing one-off fakes.
- Deterministic tests never reach the network: `tests/conftest.py` fails a test
  that connects to anything but loopback or looks up a real name. They never
  touch real user data (the live-state guard) or the checkout's git repository.
- Mark a deterministic test that takes about a second or more, or starts real
  processes, `@pytest.mark.slow`; it runs nightly, not per pull request.
- Mark tests of OS-sensitive code (process trees, paths, secret storage,
  launcher, updater, installer, plugin and MCP runtimes) `pytest.mark.platform`;
  a check fails when a test module importing such a module lacks the marker.
- Security-sensitive behaviour (sandbox and import gate, shell classification,
  MCP safety, approvals, auth/tokens/secrets, updater/installer, channel
  delivery semantics, plugin isolation) keeps a behaviour test in the pull
  request lane, never only a `slow` one.
- Snapshots are committed; record one on purpose with `ROW_BOT_UPDATE_SNAPSHOTS=1`.
- Avoid sleeps, real clocks, real users, or globally installed services in
  deterministic lanes.

## Subsystem Cautions

- Providers: keep provider IDs and provider-qualified model refs explicit; live
  catalogs and provider calls must be faked or opt-in. A built-in provider's key
  goes only to its own catalog address, never one from the environment
  (`providers/own_address.py`).
- Channels: do not send real messages in deterministic tests; preserve `None`
  versus `[]` delivery semantics.
- Memory/knowledge: never read or mutate real user memory in tests; cover
  relation normalization, recall ranking, deduplication, migration, wiki sync,
  Dream Cycle idle/busy behavior, and repair paths.
- MCP: use fake stdio/HTTP/SSE transports by default; destructive tools must be
  approval-gated; only Hands-off, chosen by the person, skips the gate.
- Developer Studio/shell: classify install, network, delete, git commit, git
  push, and PR actions conservatively; test sandbox import gates.
- Designer/UI: reuse the React client primitives in `frontend/src/ui` and
  deterministic export/snapshot checks; run `npm --prefix frontend run check`
  for client changes; report manual visual checks when needed.
- App catalog: a release ships its catalog files as one pack (`integrations/pack.py`); list a new catalog file
  in `pack.PARTS`. It ships unsigned while `PUBLIC_KEYS` is empty; a key is never made or used in CI.
- Installers/release: never add signing secrets to CI. Windows signing is
  local-only (Certum SimplySign, `scripts/release_windows.ps1`); macOS
  notarization is automated in `release.yml` with the existing Apple secrets.

## Release Flow

1. Prepare release changes on a branch.
2. For an actual versioned release, run `python scripts/cut_release.py X.Y.Z`.
3. Run `uv run python scripts/run_test_matrix.py pr`, open the release-prep PR,
   merge it after `CI / ci-ok` passes, and wait for CI on the merge commit.
4. Tag the merge commit and run `.github/workflows/release.yml` from the tag.
   Its `release-gate` checks the version and lock files and refuses a run that
   is not from the tag or a commit without a green `CI / ci-ok`; it runs the
   nightly suite once only if that commit has no green nightly run. Nothing
   else is re-tested. `dry_run: true` builds any branch and publishes nothing.
5. Each build install-smokes its own package (`.github/actions/smoke-*`) and
   rehearses a background update from the release's own update parts
   (`scripts/build_update_parts.py`). macOS is notarized and stapled in the run
   (`scripts/macos_notarize.py`; `notarize-finish.yml` finishes a slow one).
   The run leaves a draft release with every file but the Windows installer.
6. `.github/workflows/installer-verify.yml` is the unsigned dry run for
   branches, with the 5.1 bridge (nightly runs its Linux job daily and Windows
   and macOS weekly).
7. Perform clean machine/VM manual smoke checks, then run
   `scripts/release_windows.ps1` on the Windows signing machine: it signs and
   packs Windows locally, writes the SHA-256 block and publishes after a typed
   confirmation, refusing while macOS is not stapled or a file is missing.

For hosts that package the image, before tagging (`docs/RELEASING.md`, Hosting
checklist): the hosting smoke in `container.yml` is green on amd64 and arm64
with its memory high-water mark under 3.2 GB, the version's "For Hosts" notes
are written (the release refuses `TODO:`), and breaking changes for hosts were
announced at least 7 days before the tag.

Manual checks outside default PR CI: real provider accounts, real MCP servers,
real channels, clean-machine installer UX, repair/upgrade/uninstall, Windows
signing, Gatekeeper first launch of the notarized DMG, and release notes review.

## Coding And Handoff

- Match surrounding style. Add type hints for new public functions.
- Use `logging`, not `print`, in shipped code.
- Keep root launch wrappers thin.
- Prefer small local helpers over broad abstractions unless the pattern already
  exists.
- Preserve cross-platform behavior with `pathlib` and careful shell syntax.
- Before handoff, report exact commands run, meaningful result counts, skips,
  warnings, blockers, and manual testing still required.
- Do not claim release readiness unless installer, signing, notarization,
  live-provider/channel, and manual UX checks are complete or documented as
  pending.
