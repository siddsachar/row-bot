# Row-Bot — Architecture & Detailed Design

> Full technical reference for every feature, module, and subsystem in Row-Bot.
> For a concise overview, see the [README](../README.md).

Row-Bot is the renamed successor to Thoth. The product name is also the design
principle for the system: **Reason. Orchestrate. Work.** The architecture keeps
those concerns separate: reasoning lives in provider-aware agent/runtime paths,
orchestration lives in the durable parent/child runtime plus tools, workflows,
channels, skills, plugins, and MCP, and work lives in local data stores owned by
the user. Apps & Skills puts MCP servers, packages, skills, accounts, and
channels behind one local catalog and reviewed install-plan model without
replacing their owners. Progressive capability catalogs keep extension scale
out of ordinary prompts, the managed Browser and native Computer Use engines keep visible
automation explicit and separately owned, the Buddy overlay projects one
selected local thread, and centralized deletion coordinates storage owners
without weakening their boundaries. One capacity-aware preparation pipeline
keeps long Agent and Chat Only conversations bounded and recoverable.

---

## Table of Contents

- [ReAct Agent Architecture](#react-agent-architecture)
- [Context Window Accounting & Rolling Compaction](#context-window-accounting--rolling-compaction)
- [Provider-Aware Reasoning Controls](#provider-aware-reasoning-controls)
- [Generation Cancellation & Stop Propagation](#generation-cancellation--stop-propagation)
- [Agent Execution Budgets & Delegation Capacity](#agent-execution-budgets--delegation-capacity)
- [Durable Parent/Child Agent Orchestration](#durable-parentchild-agent-orchestration)
- [Agent Profiles, Goal Mode & Child Agents](#agent-profiles-goal-mode--child-agents)
- [Long-Term Memory & Knowledge Graph](#long-term-memory--knowledge-graph)
- [Wiki Vault](#wiki-vault)
- [Dream Cycle](#dream-cycle)
- [Document Knowledge Extraction](#document-knowledge-extraction)
- [Brain Model & Providers](#brain-model--providers)
- [Run On This Computer](#run-on-this-computer)
- [Embeddings & Vector Indexing](#embeddings--vector-indexing)
- [Voice Input & Text-to-Speech](#voice-input--text-to-speech)
- [Shell Access](#shell-access)
- [Browser Automation](#browser-automation)
- [Native Computer Use (Beta)](#native-computer-use-beta)
- [Payments (Preview)](#payments-preview)
- [Google Calendar](#google-calendar)
- [Vision](#vision)
- [Workflows & Scheduling](#workflows--scheduling)
- [Designer Studio](#designer-studio)
- [Developer Studio](#developer-studio)
- [Custom Tools](#custom-tools)
- [Row-Bot Status & Identity](#row-bot-status--identity)
- [Self-Knowledge & Insights](#self-knowledge--insights)
- [Controlled Self-Evolution](#controlled-self-evolution)
- [Proactive Row-Bot](#proactive-row-bot)
- [Learning (Preview)](#learning-preview)
- [Messaging Channels](#messaging-channels)
- [Tunnel Manager](#tunnel-manager)
- [X (Twitter) Tool](#x-twitter-tool)
- [Tool Guides](#tool-guides)
- [Progressive Tool & Skill Discovery](#progressive-tool--skill-discovery)
- [Skills Hub & Skill Activation](#skills-hub--skill-activation)
- [Image Generation](#image-generation)
- [Video Generation](#video-generation)
- [Apps & Skills](#apps--skills)
- [MCP Client & External Tools](#mcp-client--external-tools)
- [Migration Wizard](#migration-wizard)
- [Legacy Thoth Upgrade Policy](#legacy-thoth-upgrade-policy)
- [Plugin System & Marketplace](#plugin-system--marketplace)
- [Auto-Updates](#auto-updates)
- [Habit & Health Tracker](#habit--health-tracker)
- [Desktop App](#desktop-app)
- [Buddy Desktop Overlay](#buddy-desktop-overlay)
- [Single-Owner Remote Access & Server Mode](#single-owner-remote-access--server-mode)
- [Docker & VPS Runtime](#docker--vps-runtime)
- [Mobile Web Companion](#mobile-web-companion)
- [Chat & Conversations](#chat--conversations)
- [Conversation Cleanup & Storage Maintenance](#conversation-cleanup--storage-maintenance)
- [Notifications](#notifications)
- [Stability & Diagnostics](#stability--diagnostics)
- [Bundled Skills](#bundled-skills)
- [Public Docs Site & Automation](#public-docs-site--automation)
- [Core Modules](#core-modules)
- [Data Storage](#data-storage)
- [Comparison with Other Tools](#comparison-with-other-tools)

---

## ReAct Agent Architecture

- **Autonomous tool use** — the agent decides which tools to call, when, and how many times, based on your question
- **30+ core tools plus discoverable external capabilities** — web search, email, calendar, file management, shell access, browser automation, opt-in native Computer Use, vision, image generation, video generation, X (Twitter), a personal knowledge graph, Agent Profiles, Goal Mode, child-agent delegation, Designer Studio, Developer Studio, Custom Tool Builder, scheduled workflows, habit tracking, Row-Bot Status self-inspection, and enabled MCP, plugin, Custom Tool, and channel tools
- **Streaming responses** — tokens stream in real-time with a typing indicator
- **Provider-aware reasoning controls** — exact-model capability metadata exposes only valid Provider default, effort, On/Off, or token-budget choices; the selected value is isolated per thread and provider-qualified model, mapped into the native transport request, and reset safely if the provider rejects it before output
- **Unified context management** — Agent Mode, tool-loop model calls, approval/orchestration resumes, and Chat Only assemble and count the complete next provider request through one capacity-aware preparation path; fixed prompt/tool overhead is checked before history compaction, old tool output is cleared first and automatic rolling compaction begins near the limit (leaving room for the reply and the summary), and one exact rebuild prevents a stale projection from entering a retry loop
- **Progressive external capability loading** — recommended Auto mode binds permitted core tools plus bounded search/invoke bridges and keeps enabled external schemas in an immutable authorized catalog until needed; eager compatibility mode remains available, and a workflow's run, being a chat turn, uses the same mode as a chat
- **Explicit prompt context/cache sections** — `prompt_context.py` assembles named stable and ephemeral sections so identity, profile, platform, self-knowledge, tool guides, manual skills, plugin skills, turn state, memory recall, Developer context, Designer context, channel state, and history have deterministic cache behavior
- **Runtime readiness routing** — before building the graph, selected models are evaluated for context headroom, provider capability metadata, tool support, and surface requirements; full agent mode, chat-only mode, and blocked states are explicit outcomes rather than accidental provider failures
- **Chat-only runtime** — models that are useful for normal conversation but cannot reliably accept tool schemas use a compact tool-free prompt, a shaped transcript without full tool bodies, and the normal streaming/persistence path
- **Profile- and skill-aware prompting** — Agent Profiles, pinned/manual skills, per-thread/per-workflow overrides, progressively selected task skills, and tool guides are resolved before prompt assembly so the agent receives only the relevant operating instructions for the current surface
- **Parent-led orchestration** — parent agents can delegate focused work to durable required or detached child runs with profile snapshots, context summaries, dependencies, tool allowlists, explicit local-folder or worktree assignments, wait/stop/status controls, and ordered parent events; required results rejoin the same authoritative parent turn instead of becoming disconnected summaries
- **Provider transcript normalization** — model-facing histories are checked for duplicate tool-call IDs, orphan tool results, invalid tool calls, empty assistant turns, and unsafe reasoning/tool artifacts before replay to custom or hosted providers
- **Centralized prompts plus self-knowledge injection** — base prompt templates live in `prompts.py`, while `self_knowledge.py` injects a dynamic identity line, capability manifest, and live runtime state so Row-Bot can describe itself accurately without stale hard-coded copy
- **Event-driven context meter** — the responsive desktop composer shows the estimated complete next input, effective capacity, and automatic compaction threshold; persisted usage restores after reopen, compact desktop layouts preserve the meter in a narrower control row, and mobile renders durable compaction notices without widening the input
- **Generation-scoped stop & error recovery** — each active generation owns a cancellation scope that closes registered provider responses, terminates registered subprocesses, wakes queued state, closes matching approvals, cancels Browser, Computer Use, shell, voice, and Buddy activity, and stops only generation-linked child runs; checkpointed model-iteration budgets and no-progress detection wind down long or repetitive tool loops; orphaned tool calls are repaired without replay, including interrupted-parent recovery after restart; provider/API errors are surfaced as persistent red toasts and saved to the conversation checkpoint so they survive thread refresh
- **Workflow cancellation** — a running workflow is a turn in its own conversation and stops as a chat turn does, from its conversation, the activity panel, or the workflow card; a run waiting on a card is ended and the card withdrawn
- **Displaced tool-call auto-repair** — if context trimming displaces tool-call/response pairs, the agent automatically detects and repairs the ordering before the next LLM call; orphaned tool calls trigger an automatic retry
- **Grouped tool traces** — repeated tool calls of the same type are grouped into quiet compact expandable rows, keeping long research, browser, and Developer runs readable while preserving individual results and real discovered-integration labels
- **Thinking retention** — non-empty reasoning/thinking text is separated from answer tokens, preserved across streaming, detached reattach, checkpoint loading, and final transcript rendering, and shown in a collapsed Thinking trace without treating reasoning-only chunks as the visible final answer
- **Date/time awareness** — current date and time is injected into every LLM call so the model always knows "today"
- **Destructive action confirmation** — dangerous operations (file deletion, sending emails, deleting calendar events, deleting memories, deleting workflows, selected settings changes) require explicit user approval via an interrupt mechanism
- **Workflow permissions are a chat's** — a workflow's run uses its approval level exactly as a chat does (Block, Ask, Auto, or Hands-off chosen by the person), on the same approval cards, plus the workflow's own "Always ask me" apps

---

## Context Window Accounting & Rolling Compaction

Context capacity is resolved before each model call and exact input preparation
is shared across Agent Mode and Chat Only. `models.py` owns the versioned
capacity policy, `agent.py` assembles, counts, compacts, and emits usage events,
`threads.py` persists validated summaries, usage snapshots, and presentation
events, and the React composer (`frontend/src/features/shell/ContextUsage.tsx`)
renders the meter.

- **Policy version 3** — `model_settings.json` distinguishes Auto from fixed
  local allocation and represents the provider/custom cap as an optional
  advanced override. Historical local 32K and provider 128K defaults migrate
  to Auto because legacy files cannot distinguish a former default from an
  explicit choice; exact values from 16,384 through 4,194,304 are preserved
  instead of being snapped to a preset
- **Capacity resolution** — `get_context_policy()` combines provider catalog or
  maintained metadata, local requested and observed Ollama allocation, and
  explicit advanced caps. Local Ollama Auto targets 65,536 tokens, bounded by
  the model's native or observed allocation; fixed 32K remains available
- **Custom endpoint authority** — custom/self-hosted endpoints are always
  treated as server-managed. Auto requires native catalog metadata, an exact
  model probe, or a manual declaration; an unknown custom capacity stays
  unavailable instead of inheriting the generic 128K remote fallback. A custom
  cap limits Row-Bot's accounting/compaction authority and does not reconfigure
  the server; llama.cpp capacity is configured with server-side `--ctx-size`,
  not an undocumented chat-completion `n_ctx` field
- **Application authority boundary** — the disclosed 128K fallback for other
  unknown remote models and most provider overrides govern trimming,
  accounting, and compaction only; they are not presented as native provider
  metadata or sent as runtime context parameters
- **Model-scoped probe evidence** — custom endpoint catalog, chat, tool,
  streaming, and context probe results carry the exact model id. Legacy
  unscoped evidence is accepted only when the endpoint exposes one model, so a
  successful tool round-trip for one model cannot make a sibling model Agent
  ready
- **Provider headroom** — usable input is the window minus a reply allowance
  (15% of a combined input/output window, 5% of an input-only limit, at most
  20K tokens), and automatic compaction starts a summary allowance below that
  (10%, at most 13K tokens): near the limit as Claude Code does (967K on a 1M
  window), and still a quarter free on small local windows. Old tool output is
  cleared first; history is summarized only if the request is still over
- **Complete next-input count** — system and contextual prompts, the projected
  transcript, images, and the exact bound tool schemas are counted together
  with LangChain's deterministic approximate counter (thinking blocks by their
  text), then calibrated per provider and model by a bounded moving average of
  provider-reported input over the estimate (`context_calibration.py`, kept in
  `usage.db`). The fixed system/tool envelope is preflighted before any history
  compaction; if it cannot fit, the turn stops with the exact token requirement
  and recovery guidance
- **One preparation contract** — Agent Mode pre-model hooks, tool-loop rounds,
  approval/orchestration resumes, and Chat Only call the same preparation and
  compaction functions, preventing the UI estimate from describing a different
  payload than the runtime path
- **Rolling user-led boundaries** — compaction selects complete older groups,
  normally retains at least two recent complete user turns, keeps tool calls
  adjacent to their results, and incrementally incorporates a prior validated
  summary. If that two-group tail cannot fit, all but the newest atomic group
  can age into the summary; an oversized current group still fails bounded
- **Untrusted historical reference** — the summary uses fixed headings for the
  current goal, constraints, completed work, state, relevant details, and next
  step, then enters the provider request inside an explicit untrusted
  `HISTORICAL_CONTEXT` boundary subordinate to the newest raw user instruction
- **Bounded compactor request** — the selected task model summarizes only the
  aged range, output is capped from effective capacity and compacted size,
  large ranges roll through several bounded requests, and Ollama summary calls
  preserve the resolved `num_ctx` while disabling hidden reasoning where needed
- **Revision-safe persistence** — summary state records mode, model/provider,
  checkpoint revision, message boundary/digest, prompt/tool/policy fingerprints,
  and creation time. A per-task lock plus compare-and-swap prevents stale or
  concurrent compaction from replacing a newer conversation
- **Concurrent-winner recovery** — when compare-and-swap loses, the runtime
  accepts only another summary that validates against the same current
  transcript and still creates sufficient safe slack
- **Exact rebuild fallback** — after a successful summary, the runtime rebuilds
  the real provider request and may compact once more if the exact result still
  exceeds the safe limit. Only the final successful summary/usage state is
  saved, preventing intermediate compaction state from repeating on the next
  model pass
- **Durable usage snapshots** — `thread_meta.context_usage_json` stores the
  event-driven estimate with capacity source/state, effective/usable/compact-at
  values, mode, model ref, checkpoint revision, and preparation/policy
  fingerprints; stale projections are cleared when model or prompt policy moves
- **Presentation-only events** — `thread_events` records idempotent compaction
  success or failure at a transcript boundary. These rows are merged into the
  visible timeline but never enter prompts, summaries, or later token counts
- **Channel claim separation** — channel-originated compaction creates one
  separately claimed notification, so a timeline event can be visible locally
  without producing duplicate external messages
- **Safe failure and overflow** — a failed compaction may continue only while
  the unchanged input remains below the usable limit; oversized failures stop
  with recovery guidance. A failure is not retried for the same input in the
  same turn (`thread_meta.compaction_failure_json`). A provider context
  overflow raises the calibration, compacts, and retries the call once; a
  second overflow stops the turn. Known
  bounded compaction failures log reason codes, while unexpected failures log
  only the exception class rather than transcript or provider content
- **Per-mode summaries and checkpoint size** — Agent mode and Chat Only keep
  their own summaries. The prepared provider request is never checkpointed (a
  resumed model call prepares it again), and a model's inline `<think>` text is
  stored as the answer's reasoning
- **Privacy boundary** — counting and policy resolution are local. Compaction
  uses the already selected task model, so a cloud-selected task sends the
  bounded aged range to that same provider as part of normal model use

---

## Provider-Aware Reasoning Controls

Reasoning is modeled as exact provider/model capability state rather than one
global switch. `providers/reasoning.py` resolves capabilities, validates and
persists selections, builds a transport-neutral request plan, and owns
display-safe fallback notices. Provider constructors translate that plan into
the native request shape, while returned reasoning is kept distinct from final
answer text.

- **Exact capability resolution** — reasoning metadata comes from the selected
  provider-qualified catalog row where available, then narrowly maintained
  exact-model data or reviewed Ollama/OpenCode family routing. A model without
  supported metadata receives no control rather than a guessed option
- **Typed selections** — `ReasoningSelection` supports Provider default,
  provider-defined effort levels, On, Off, and positive token budgets; each
  choice is validated against the exact model's supported values and bounds
- **Thread and model isolation** — `thread_meta.reasoning_selections_json`
  stores selections by canonical `model:<provider>:<model>` ref. Switching
  models restores that model's own value, and unsupported stale selections are
  cleared back to Provider default with a visible notice
- **Shared visible controls** — desktop Chat, Designer, and Developer composers
  render the same Thinking picker beside Model and Approval controls; the
  compact mobile chat exposes the corresponding control. `/reasoning` can
  inspect or change the current value, and a bare desktop/mobile command opens
  the visible picker
- **Channel command parity** — Telegram, Discord, Slack, WhatsApp, and SMS
  command paths validate `/reasoning default`, provider effort names, `on`,
  `off`, or `budget <tokens>` against the channel thread's selected model
- **Native request mapping** — OpenAI/Codex, Anthropic/Claude Subscription,
  Google, xAI, Ollama/Ollama Cloud, OpenRouter, OpenCode, and custom-compatible
  runtimes receive only their supported effort, thinking, enable/disable, or
  budget fields; request-plan fingerprints also keep model caches isolated
- **Custom endpoint controls** — advanced custom endpoint settings can declare
  Auto/On/Off reasoning, an optional budget, replay support, and bounded extra
  request JSON. Reasoning fields are preserved in provider-facing history only
  when replay was explicitly declared
- **Reasoning stream separation** — native reasoning blocks, compatibility
  metadata, and `<think>` streams are decoded into reasoning events; answer
  text remains a separate stream, and callback isolation prevents duplicate
  token or reasoning events through wrapper layers
- **Single compatibility retry** — `providers/transports/reasoning_fallback.py`
  retries one provider rejection of an explicit reasoning setting with Provider
  default only before any output is emitted. It clears the saved override and
  queues a local notice, but never retries authentication, rate-limit, timeout,
  cancellation, server, or mid-stream failures

---

## Generation Cancellation & Stop Propagation

Stop is modeled as generation-scoped control state rather than a UI-only event.
`cancellation.py` binds one `CancellationScope` to an active generation and lets
provider transports, subprocesses, tools, and child-agent scheduling register
cleanup callbacks against that scope. This keeps cancellation local to the turn
the user stopped while allowing blocked I/O to be interrupted immediately.

- **Scope lifecycle** — `request_generation_stop()` marks the active generation stopped, sets its stop event, cancels its scope, detaches or wakes queued UI state, closes a matching pending interrupt, emits one terminal Buddy event, and leaves unrelated generations and child runs untouched
- **Provider request stop** — every request sent through `providers/transports/cancellable_http.py` registers with the scope as it starts, and Stop shuts the request's socket down, waiting for headers or mid-stream, on every OS (closing it doesn't wake a blocked read on Linux, and the provider never sees the client go); one connection per request, so Stop ends only that run's request. The SDK clients of direct OpenAI, Anthropic, xAI, MiniMax, OpenRouter, OpenCode, and compatible runtime construction paths (`anthropic_cancellable.py`, `openrouter_cancellable.py`) are built on it, with stopped errors the SDKs pass on without retrying
- **Custom transport propagation** — Codex, Ollama Cloud, xAI OAuth Responses, and the shared OpenAI-compatible transport send through the same clients; Claude Subscription registers its CLI run with the same scope
- **Cancellable subprocesses** — `process_cancellation.py` starts process groups, captures stdout/stderr into temporary files, enforces timeouts, and terminates the group when the generation scope is cancelled; file-backed capture lets the directly launched process define completion even when a deliberately detached descendant inherits output handles, and shell/Developer commands return explicit stopped or timed-out results without an unbounded second drain
- **Tool integration** — Browser and Computer Use actions, MCP probes/tool calls, shell sessions, Developer runtime processes, voice-agent turns, and Buddy's selected-thread Stop path check or register with the current scope at their blocking boundaries
- **Child-run ownership** — generation-linked async child runs are tracked separately from older or independently started child work, so Stop terminates only the runs created for that generation
- **Cross-client approval finalization** — pending interrupt ownership can hand off between Buddy and the full UI, but generation and thread identity are revalidated before a decision; a denial or Stop settles the interrupt before cleanup so a stale callback cannot resume the model
- **Cancellation-safe finalization** — UI and channel delivery paths distinguish cancellation from successful final output, clean partial previews, avoid false completion persistence, preserve only matching Browser/Computer takeover or approval pauses, and retain durable state needed for a later user turn
- **Deterministic coverage** — focused tests close fake HTTP responses, terminate fake subprocess groups, cancel provider and tool waits, wake generation queues, and prove unrelated child runs survive

---

## Agent Execution Budgets & Delegation Capacity

Agent limits are explicit application state rather than hidden framework
recursion constants. `agent_budget.py` owns one checkpoint-safe budget per
logical turn, while `agent_settings.py` owns the application-wide defaults used
by new parent and child runs.

- **Narrow checkpoint schema** — each turn stores a schema version, opaque budget id, logical turn id, maximum and used model iterations, finalization flags, and terminal reason without persisting tool arguments or model input
- **Provider-response charging** — a pre-model hook verifies remaining capacity immediately before a provider call, and a post-model hook charges exactly one iteration only after a successful provider response
- **Derived graph ceiling** — the LangGraph recursion limit is calculated from remaining model iterations, keeping the framework guard above the authoritative product budget instead of using it as the user-visible limit
- **Interrupt and resume continuity** — approvals and other checkpoint interrupts keep the same budget identity and used count; legacy interrupted checkpoints without a budget receive one bounded migration value before resuming
- **Exactly-once terminal response** — budget exhaustion claims one tool-free finalization pass, persists its started/completed state, and prevents duplicate finals when UI, child-run, or resume paths observe the same terminal condition
- **No-progress detection** — exact tool name/argument requests are represented only by a process-keyed HMAC digest; the fourth identical request is blocked and a continued fifth request terminates the turn as `no_progress`
- **Durable progress** — successful model rounds update `agent_runs.model_iterations_used`, the snapshotted maximum, and heartbeat/active-time metadata without copying model inputs into the Agent Run database
- **Typed runtime settings** — `agent_settings.json` stores maximum work rounds, nested child levels, active children per parent, active children across the application, and optional child active-time seconds through validated atomic writes
- **Reviewed defaults** — new runs default to 90 model iterations, one child level, three active children per parent, eight active children globally, and no child timeout
- **FIFO capacity queue** — `agent_runner.py` admits a child only when both parent and global capacity are available; excess children remain queued in order and can still be stopped while waiting
- **Snapshot semantics** — each Agent Run stores the effective settings snapshot it started with, so later Settings changes affect only new runs and cannot alter an interrupted or active run mid-flight
- **Active-time timeout** — the optional child timer starts only after capacity and any write lock are acquired, excludes queue time, and records `timeout` as a durable terminal reason

---

## Durable Parent/Child Agent Orchestration

`agent_orchestrator.py` turns child delegation into a durable parent-led state
machine. One orchestration is bound to a parent thread and generation. The
original parent can suspend after starting required work, wake on durable child
or user events, run more model passes, delegate later waves, and produce the
single authoritative final answer.

- **Versioned orchestration store** — `agent_orchestrations`,
  `agent_orchestration_members`, and `agent_orchestration_messages` live beside
  Agent Runs in `tasks.db`; schema repair and JSON normalization fail toward
  bounded empty values rather than leaving partial state active
- **Generation identity** — concurrent creation for the same parent generation
  resolves to one orchestration, preventing two parent coordinators from owning
  the same turn
- **Required and optional members** — required children participate in the
  parent's completion barrier; detached children remain durable and visible but
  cannot hold the foreground response open
- **Dependency graph and waves** — a child may depend on members from the same
  orchestration, later delegation waves remain attached to the original parent,
  and superseded retry attempts cannot satisfy a barrier twice
- **Ordered parent inbox** — child lifecycle events, approval requests,
  completions, retries, user steering, and stop requests are persisted and
  consumed in order; duplicate callbacks coalesce onto one event identity
- **Live group joins** — `wait_for_required_group()` checkpoints the exact
  required event set so a foreground parent can join children inside one stream
  when they finish promptly and safely suspend when the wait bound is reached
- **Parent lease** — only one background parent runner can claim an
  orchestration at a time; lease release and wake coalescing prevent concurrent
  model passes when several children finish together
- **Checkpoint binding** — suspension records the parent checkpoint id,
  namespace, output metadata, selected model, approval mode, and active
  Developer/Designer resource identity before the foreground generation exits
- **Initial continuation snapshot** — the first asynchronous `delegate_work`
  call stores a whitelist of durable parent config, enabled tools, model,
  approval, workspace/project, channel, and voice fields before ToolNode
  returns; internal Pregel callbacks and other non-serializable graph state are
  excluded
- **Approval continuity** — parent and child approvals persist independently;
  a decision resumes the original checkpoint, and handled approval payloads are
  not reused for later interrupts
- **Steering** — later user input is routed into the active orchestration inbox
  and wakes the parent promptly while child completion events remain ordered and
  coalesced
- **Transient retry** — classified provider/runtime failures can create one
  replacement attempt that inherits the logical member, dependency position,
  and parent return path
- **Exactly-once finalization** — acknowledgement, result synthesis, local chat
  output, channel delivery, and Goal continuation use durable claims and
  idempotency keys so callback races cannot duplicate a final response
- **Surface-aware delivery** — local chat, supported channels, voice, and Buddy
  observe the same durable parent lifecycle; failed channel delivery remains
  retryable without replaying successful output
- **Stop semantics** — an individual member can stop without cancelling its
  siblings, while group stop wakes the parent so it can explain the partial or
  cancelled outcome naturally
- **Restart repair** — startup repair materializes any already-recorded child
  terminal events, marks unsafe in-flight work interrupted, and waits for an
  explicit resume instead of invoking providers during recovery
- **Parent checkpoint repair** — explicit resume reconstructs the recorded
  parent config, closes only unanswered tool calls with an interrupted marker,
  never replays the abandoned call, and refuses recovery if the checkpoint
  cannot be repaired safely
- **Resume revalidation** — explicit resume checks agents, model readiness,
  workspace/worktree state, and the exact Designer project binding before
  requeueing only interrupted required work; if required children are already
  terminal, it wakes the original parent even for an older v2 row whose initial
  continuation snapshot is empty
- **Bounded result packet** — ordered member results and worktree references are
  capped before parent synthesis, preserving useful handoff context without
  allowing unbounded child output into the prompt

---

## Agent Profiles, Goal Mode & Child Agents

Agent Profiles and Goal Mode sit above the base ReAct loop. They let a normal
conversation become a visible, role-aware work session without turning Row-Bot
into an unbounded autonomous system.

### Agent Profiles

- **Profile model** — `agent_profiles.py` stores built-in and user profiles with slug, display name, description, when-to-use guidance, instructions, handoff contract, enabled state, and JSON policy blocks for tools, skills, context, workspace, and approvals
- **Profile snapshots** — each run receives a profile snapshot so long-running child agents keep the instructions and policy they started with even if the profile library changes later
- **Prompt integration** — `agent.py` injects the active profile as a structured system context for normal agent runs and chat-only turns; missing or disabled profiles produce a model-visible warning and user-facing recovery guidance instead of failing silently
- **Thread binding** — `threads.py` stores the selected profile for a thread, while `profile_library.py`, `profile_picker.py`, and slash/profile commands expose selection and review without requiring manual config edits
- **Policy summary** — profile prompt context includes capability, context, workspace, and pinned profile skills so the model sees a compact boundary rather than the entire profile JSON; a profile lists no tools, so every turn has the tools a chat has and its capability and the approval level decide what may run
- **Built-in profiles** — the bundled profile library provides focused roles for research, review, implementation, orchestration, and other repeatable work patterns; users can duplicate or save profiles when a successful run should become reusable guidance

### Goal Mode

- **Durable goal state** — `goals.py` persists the current thread goal with objective, status, progress, evidence, blockers, next step, turn count, max turns, active run id, and completion/block verdict metadata
- **Goal tools** — `tools/goal_tool.py` registers `goal_update` and `goal_status` so agents can report progress, evidence, blockers, or completion through structured state instead of relying only on prose in the transcript
- **Visible progress** — the conversation's goal card shows the goal's state, the turn count, the verifier's latest reason, Pause, and Stop
- **Channel support** — channel command/runtime paths carry goal context so work started from Telegram, WhatsApp, Discord, Slack, or SMS can still update the same durable thread goal
- **Bounded persistence** — goals are local records, not hidden background mandates; users can clear or replace them, and goal completion is based on evidence plus explicit agent status rather than unchecked self-assertion
- **Orchestration continuation** — a parent orchestration final records one Goal turn, then `after_orchestration_completion()` applies the normal evidence/budget decision and can start the next Goal turn without duplicating the completed answer

### Child-Agent Runs

- **Durable run store** — `agent_runs.py` stores child-agent runs with parent thread id, parent run/message ids, orchestration membership, objective, display name, profile id/snapshot, context summary, enabled tools, model override, skills/tools overrides, approval mode, status, status message, summary, and event history
- **Runner lifecycle** — `agent_runner.py` queues, starts, waits for, stops, and finalizes child runs while preserving terminal states and recent events for parent inspection and returning orchestration members through the durable parent inbox
- **Capacity and timeout policy** — child runs queue against snapshotted per-parent/global concurrency limits, enforce configured nesting depth, and can use an opt-in active-execution timeout that excludes queue time
- **Delegation tools** — `tools/agent_tool.py` exposes `delegate_work`, `agent_status`, `agent_wait`, `agent_stop`, `agent_profiles`, `agent_profile_save`, `agent_message`, and `agent_promote`; delegation can mark work required or detached, attach same-orchestration dependencies, or register one existing `developer_workspace_path` for the child, mutually exclusive with a saved workspace id
- **Parent visibility** — parent agents can inspect one run, list child runs for the current thread, join a required group, wait for a result, or record steering for queued/non-terminal work; compact group/member cards and lifecycle state survive checkpoint reloads and queued parent turns
- **Parent-thread approvals** — child-agent approval requests are serialized through `approval_messages.py` and `agent_run_messages.py`, appended once to the parent thread, and refreshed through run-state keys so background work cannot wait invisibly
- **Approval explanations** — approval cards prefer a bounded, redacted model-supplied reason while preserving the raw command/action payload for the real safety decision; shell and Developer tools accept a dedicated `approval_reason` field
- **Terminal channel notices** — async child completions can enqueue a compact once-only notice for the originating channel; failed delivery remains pending and is reconciled when channels auto-start again
- **Promotion paths** — completed child runs can be promoted into a new Agent Profile or a disabled manual workflow; both paths are approval-gated and leave artifacts reviewable before reuse
- **Tool allowlists** — profile and delegation tool allowlists flow into agent graph construction; plugin and MCP tools honor the allowlist so a child agent can run with a narrower tool surface than the parent
- **Workspace-keyed write locks** — write-capable children assigned to the same Developer workspace still serialize, while children assigned to distinct registered local folders receive distinct lock keys and may run concurrently; changing only the shell CWD never bypasses workspace ownership
- **Status diagnostics** — Row-Bot Status can report agent/profile/run state, making delegated work visible to diagnostics and support flows rather than trapping it in transient UI state
- **Budget diagnostics** — run rows expose safe used/maximum model-iteration counts and terminal reasons, while active settings and dispatcher capacity remain queryable without exposing prompts or tool arguments
- **Durable activity projection** — `get_thread_orchestration_activity()` derives blocking, approval, retry, detached, interrupted, stopped, and terminal state for sidebar, mobile, Agent drawer, Buddy, and streaming surfaces from persisted state rather than UI-local timers

---

## Long-Term Memory & Knowledge Graph

Row-Bot doesn't just store isolated facts — it builds a **personal knowledge graph**: a connected web of people, places, preferences, events, and their relationships. Every memory is an entity linked to others through typed relations, so the agent can reason about how things in your life connect.

- **Entity-relation model** — memories are stored as entities with a type, subject, description, aliases, and tags; entities are connected by typed directional relations (e.g. `Dad --[father_of]--> User`, `User --[lives_in]--> London`)
- **10 entity types** — `person`, `preference`, `fact`, `event`, `place`, `project`, `organisation`, `concept`, `skill`, `media`
- **Memory tool** — 7 sub-tools let the agent save, search, list, update, delete, **link**, and **explore** memories through natural conversation
- **Link memories** — the agent can create relationships between any two entities, building a richer graph over time
- **Explore connections** — the agent can traverse the graph outward from any entity, discovering chains of relationships for broad questions like family, work, and projects
- **Interactive memory visualization** — a dedicated **Knowledge** surface renders the entire knowledge graph as an interactive network diagram with search, filters, full-graph / ego-graph toggle, and detail cards
- **Bounded auto-recall policy** — before every response, `memory_policy.py` builds a deterministic recall query, retrieves candidates, scores them against tier/status/confidence/evidence/recency/query fit, applies a context-aware token budget, and records a compact recall trace for diagnostics
- **Hybrid recall candidates** — recall combines FAISS semantic search, FTS5 lexical search, keyword fallback, and graph-neighbor expansion; strong seed memories can pull in related entities with relation confidence and hop metadata
- **Bounded semantic fallback** — missing, failed, or slow local embedding loads set a structured fallback code and continue through lexical, keyword, and graph retrieval instead of blocking the turn or downloading a model implicitly
- **Single visible fallback notice** — `memory_policy.py` deduplicates one display-safe notice per generation, explains the local model recovery action, and records timing/status metadata without including memory content
- **Recall-safe retrieval** — candidate inspection does not mutate memory state; only memories actually injected into the turn are reinforced with `recalled_at` and recall-count metadata
- **Automatic memory extraction** — a background process scans past conversations once the app is idle after startup and every 2 hours while it stays idle, extracting entities and relations the agent missed during live conversation; each conversation keeps a watermark (the last messages read, by id and content hash, and their checkpoint), so a run sends only the messages since then plus two before them as context, keeps the newest when they exceed the 6,000-character budget, and skips conversations whose messages did not change (a rename or a setting does not count); the run stops when the person comes back or a turn starts; the open conversation, workflow threads, delegated Agent threads, Row-Bot's temporary threads, the per-turn context and app events are excluded; assistant messages are truncated to 200 chars to prevent extracting from AI-generated content; low-confidence relations are skipped and conflicting facts can be marked for review instead of overwriting high-authority user edits
- **Deterministic deduplication** — both live saves and background extraction check for existing entities by normalized subject before creating new entries; cross-category matching prevents fragmentation; alias resolution ensures related names merge; richer content is always kept
- **Memory evolution metadata** — `memory_evolution.py` normalizes status (`active`, `needs_review`, `superseded`, `archived`), tier (`core`, `semantic`, `episodic`, `resource`), confidence, evidence, source context, manual edits, superseding, archival, and journal entries
- **Vague-type banning** — `related_to`, `associated_with`, `connected_to`, `linked_to`, `has_relation`, `involves`, and `correlates_with` are rejected before saving, preventing noisy low-value edges
- **Relation pre-normalization** — alias forms are canonicalized before ban, confidence, and dedup checks
- **67 valid relation types** — curated vocabulary with 60+ alias mappings plus document-specific relations like `extracted_from`, `uploaded`, `builds_on`, `cites`, `extends`, and `contradicts`
- **Source and audit tracking** — each entity is tagged with its origin (`live`, `extraction`, `dream_*`, document-derived, wiki-synced, or manual) plus audit metadata such as status, tier, confidence, evidence, source context, and user-modified timestamps
- **Semantic and lexical recall indexes** — FAISS vectors are backed by the configured embedding provider, while an optional FTS5 entity index supports exact/keyword recall and fallback search
- **Memory IDs in context** — auto-recalled memories include their IDs so the agent can update or delete specific entries when the user corrects previously saved information
- **Consolidation utilities** — built-in duplicate consolidation merges near-duplicate memories that may accumulate over time
- **Local SQLite + NetworkX + FAISS storage** — entities and relations live in `~/.row-bot/memory.db`, mirrored in a NetworkX graph for traversal, with FAISS vectors in `~/.row-bot/memory_vectors/`
- **Knowledge audit UI** — browse, search, visualize, review, restore, supersede, archive, and bulk-delete memories from the Knowledge tab and entity editor, including graph statistics, audit badges, recall traces, and the memory evolution journal

---

## Wiki Vault

The knowledge graph can be exported as a structured **Obsidian-compatible markdown vault** — one `.md` file per entity with YAML frontmatter, `[[wiki-links]]`, and auto-generated indexes.

- **Vault structure** — entities grouped by type (`wiki/person/`, `wiki/project/`, `wiki/event/`, etc.) with one `.md` file per entity; sparse entities (<20 chars) roll up into `_index.md` per type; per-type indexes and a master `index.md` are auto-generated on rebuild
- **YAML frontmatter** — each article includes `id`, `type`, `subject`, `aliases`, `tags`, `source`, `created`, and `updated` metadata
- **Text-stable entity IDs** — `id` is quoted on export and parsed as text even when an older vault wrote it unquoted, preventing numeric-looking identifiers from being coerced by JSON/YAML-style parsing
- **Wiki-links** — related entities linked via `[[Entity Name]]` syntax, enabling Obsidian backlinks and graph view
- **Connections section** — outgoing and incoming relations listed with arrow notation
- **Live export** — entities are exported on save, deleted on entity removal, and rebuilt on batch operations
- **Search** — full-text search across all `.md` files with title, snippet, and entity ID results
- **Conversation export** — any thread can be exported as a vault-compatible markdown file
- **Agent tools** — `wiki_read` and `wiki_export_conversation` let the agent read an article and export a conversation; the vault's numbers are in `row_bot_status` (`memory`), and a full rebuild is the person's, in Settings › Memory & documents › ⋯ › Rebuild vault files
- **Settings UI** — enable/disable toggle, vault path configuration, stats display, rebuild, and open-folder actions in the Knowledge tab

---

## Dream Cycle

A 5-phase background daemon refines the knowledge graph during idle hours and ends with an insight-generation pass over recent system activity.

- **Phase 1: Duplicate merge** — entities with ≥0.93 semantic similarity and same type are merged; the LLM synthesizes the best description, aliases are unioned, and relations are re-pointed to the survivor
- **Subject-name guard** — entities with different normalized subjects require ≥0.98 similarity to merge, preventing false merges of distinct people or concepts
- **Phase 2: Description enrichment** — thin entities (<80 chars) appearing in multiple conversations get richer descriptions from conversation context and graph neighborhood
- **Phase 3: Confidence decay** — stale `dream_infer` relations older than 90 days lose 10% confidence per cycle; very low-confidence edges are pruned automatically
- **Phase 4: Relationship inference** — co-occurring entity pairs with no meaningful edge are evaluated for a specific typed relation; hub diversity caps, batch rotation, half-overlap reuse and multi-excerpt evidence improve quality
- **Evidence cache** — a merge, enrichment or inference the model turned down is remembered with a hash of the exact prompt it read (`dream_rejections.json`), and is asked again only when the entities or the conversation evidence change, or after 30 days
- **Phase 5: Insights analysis** — the system captures a snapshot of recent logs, provider/model/media configuration, channels, task state, memory stats, skills, and existing insights, feeds it to `DREAM_INSIGHTS_PROMPT`, and stores actionable results in `insights.py`; the call is skipped when the snapshot is the one the last analysis read
- **Cacheable prompts** — each `DREAM_*` prompt puts its rules before the entities and evidence, so consecutive calls share a prefix
- **Three-layer anti-contamination** — sentence-level excerpt filtering, deterministic post-enrichment validation, and strengthened prompting prevent cross-entity fact bleed
- **Busy check** — defers while Row-Bot is in use: the app idle check and any generation in flight. Ollama's `/api/ps` only lists loaded models (a model stays loaded for its keep-alive), so it is not consulted
- **Configurable window** — default 1–5 AM local time; checks every 30 minutes if enabled, idle, in window, and not yet run that day
- **Dream journal** — all operations logged to `~/.row-bot/dream_journal.json` with cycle ID, summary, duration, merges, enrichments, inferences, insights, and errors
- **Post-cycle rebuilds** — FAISS is rebuilt after the cycle, and the wiki vault is regenerated when enabled so downstream views stay in sync
- **Manual trigger** — a dedicated Dream button in the Knowledge surface can start the cycle immediately
- **Settings UI** — enable/disable toggle, quiet window controls, and last-run summary in the Preferences tab

---

## Document Knowledge Extraction

Uploaded documents now move through a durable bounded pipeline before structured
knowledge is committed to the graph. `document_uploads.py` owns disk-first
staging, `document_jobs.py` owns queue state and recovery, `document_index.py`
owns atomically published retrieval shards, and `document_extraction.py` owns
resumable map/reduce knowledge extraction.

- **Streaming staging** — uploads are read in chunks of at most 1 MiB, hashed
  incrementally, capped at 256 MiB per file, and rejected before acceptance when
  they would cross the 2 GiB staging free-space reserve
- **Path containment** — original names are sanitized, stored names include the
  opaque job id, staging/work/completed paths remain under the ingestion root,
  and interrupted cleanup removes only the current job's temporary directory
- **Content identity** — SHA-256 content hashes skip duplicates already indexed
  or selected twice in one batch, while files with the same display name and
  different bytes coexist under stable document IDs
- **Durable batch/job state** — `document_ingestion/jobs.db` records validated
  stages and statuses, per-job progress, batch pause/cancel flags, source paths,
  embedding metadata, error codes, searchable state, and extraction checkpoints
- **Single-flight supervisor** — one process lock and one renewable SQLite lease
  serialize background work; FIFO selection indexes every document in a batch
  before starting extraction so search becomes available promptly
- **Recovery** — restart recovery restarts interrupted index builds, resumes
  extraction from persisted summaries, fails missing sources explicitly, clears
  expired leases, and retires orphan staging/work directories
- **Queue controls** — batches and jobs support persisted pause/resume, cancel,
  retry-failed, clear-finished, and active-document cancellation without using
  sleeps or UI-only state
- **Bounded vector build** — embeddings are requested in batches of at most 32
  chunks and written into document segments capped at 2,000 chunks
- **Atomic publication** — a document is built under unpublished work state and
  becomes searchable only when its shard metadata is committed into the corpus
  manifest; failed manifest replacement leaves the previous corpus visible
- **Deterministic retrieval** — `DocumentVectorStoreFacade` merges compatible
  sharded results with compatible legacy FAISS data, sorts deterministic top-k
  candidates, excludes stale embedding configs, and honors legacy tombstones
- **Rolling map phase** — ordered overlapping text windows are summarized to
  persisted map rows; cancellation and provider failures are checked between
  calls so a retry starts at the next incomplete window
- **Hierarchical reduce phase** — summaries are reduced in persisted groups of
  at most eight until one final article remains, bounding every provider input
  and allowing restart at the next incomplete level/group
- **Extract phase** — core entities and relations are pulled from the final
  article; extraction remains capped at 12 entities per document and uses the
  curated 67-relation vocabulary plus existing quality gates
- **Idempotent finalization** — the document hub, raw Wiki Vault copy, extracted
  graph content, and batch-wide graph/wiki rebuild are committed by document id
  and guarded against duplicate completion callbacks
- **Source provenance** — document hubs and extracted facts retain resource-tier
  metadata, evidence, content identity, stored/original names, and
  `extracted_from` edges without blindly overwriting personal memories
- **Visible operations** — Documents settings shows batches, jobs, progress,
  controls, indexed records, and embedding mismatch warnings; the status bar
  shows the active file/stage and queue/index health covers corruption, missing
  sources, partial shards, and orphan data
- **Supported formats** — PDF, DOCX, TXT, Markdown, HTML, and EPUB remain
  supported through lazy/page-aware loaders where available
- **Per-document cleanup** — removal targets the document id, retires its source,
  deletes only its shard and source-tagged graph content, and releases cached
  embedding resources

---

## Brain Model & Providers

The brain model is Row-Bot's default LLM — the model used for conversations, memory extraction, dream analysis, and any thread, profile, child-agent run, or workflow without a specific override. It is selected during setup or later from Settings, and can come from the supported local runtime, a hosted provider, OpenCode Zen/Go, Requesty, ChatGPT / Codex, Claude Subscription, xAI Grok OAuth, Ollama Cloud, or a custom OpenAI-compatible endpoint.

Row-Bot is local-first in its data model, but model routing is provider-neutral. Local models remain a first-class path for offline and private use, while hosted and self-hosted models can be selected per thread, workflow, Agent Profile, child-agent run, Developer workspace, or media surface. The setup wizard determines the initial default; on the local path, Row-Bot uses one of the models already exposed by the local runtime, with 14B-class models recommended for stronger agent/tool behavior.

Provider models are supported for users without a dedicated GPU, for frontier reasoning on demand, or for trying many providers without downloading large local weights. Row-Bot supports opt-in provider models through **OpenAI** (direct API), **Anthropic** (Claude through the API-key route), **Google AI** (Gemini), **xAI** (direct Grok API), **xAI Grok OAuth** (subscription/OAuth-backed Grok runtime and Grok Imagine media), **MiniMax** (live catalog through the Anthropic-compatible API), **OpenCode** providers, **OpenRouter** (many third-party models), **Atlas Cloud** (OpenAI-compatible access to Atlas-hosted chat, agent, and vision models discovered from the live provider catalog), **Requesty** (OpenAI-compatible model gateway with Requesty-specific catalog metadata), **Ollama Cloud** (direct API and local daemon cloud-tagged models), **ChatGPT / Codex** (subscription-backed Codex models), **Claude Subscription** (subscription-backed Claude models), and Custom/Self-hosted OpenAI-compatible endpoints such as oMLX, LM Studio, vLLM, llama.cpp, LocalAI, LiteLLM, SGLang, or private gateways. Provider connections, health, and credential sources are configured from Settings -> Providers; model catalog browsing, pinning, and defaults live in Settings -> Models.

The `providers/` subsystem now owns provider config, auth metadata, model catalog normalization, capability and reasoning resolution, runtime construction, display-safe status, runtime readiness, and Quick Choices. Model selections are preserved as provider-qualified refs (`model:<provider>:<model>`) at UI and settings boundaries so a local/custom model does not silently fall back to OpenRouter, xAI, or another provider when multiple providers expose the same or unknown bare model id. Existing public functions in `models.py` remain as compatibility facades while provider-backed selection is rolled through the app. Settings -> Models pickers are intentionally Quick Choice surfaces: catalog rows must be pinned before they become everyday Brain, Vision, Image, or Video choices, while the current default can still appear as a fallback value. `providers/model_catalog_cache.py` refreshes hosted-provider and local-runtime catalog rows in the background so Settings can render from cache without blocking on large remote catalogs. Targeted and scheduled refreshes iterate registered providers, including Codex subscription discovery, and commit rows provider-by-provider. Empty, failed, or partially paginated results retain that provider's last-known-good rows; successful results replace only that provider's rows. Provider Settings surfaces whether the current snapshot came from a live refresh, cache, or fallback.

Live catalog fetches obtain secrets through
`providers/auth_store.get_provider_secret()` rather than the legacy generic
environment-key facade. OpenAI, Ollama Cloud, OpenRouter, Requesty, Anthropic,
Google, xAI, MiniMax, OpenCode, and Atlas Cloud can therefore refresh from a
provider-scoped secret saved in Settings even when no duplicate legacy key or
environment variable exists. Catalog rows remain provider-qualified and secret
values never enter cache metadata.

OpenCode Zen and OpenCode Go use a two-source native routing catalog. A refresh
intersects the gateway's live `/models` response with the public
`https://models.dev/api.json` registry, then maps the registry's per-model npm
package to OpenAI Chat, OpenAI Responses, Anthropic Messages, or Google GenAI.
Each provider-qualified row retains context, modalities, tool, streaming, and
reasoning metadata, so a newly listed supported model can become runnable after
refresh without a hard-coded name. The registry is fetched once per full
refresh; valid empty gateway results clear stale rows, gateway/registry failures
preserve the provider's last-known-good cache, cold failures use the static
fallback, and Zen/Go outcomes remain isolated. Cached native routes restore
after restart; older rows use the narrow static classifier, while malformed or
unsupported packages fail closed with display-safe diagnostics.

Runtime readiness is evaluated before agent execution. `providers/readiness.py`, `providers/resolution.py`, and `providers/capability_resolution.py` resolve the selected model/provider, inspect cached capability snapshots, probe uncertain local/custom models when needed, compare the effective context window against tool-schema requirements, and return one of three outcomes: full agent mode, chat-only mode, or blocked with user-facing guidance. Custom probe evidence is scoped to the exact model: a successful chat check makes only that model conversational, and Agent readiness still requires its own successful tool round-trip. Forced-agent surfaces such as workflow execution, approval resumes, and Designer text generation request agent mode explicitly; normal chat can fall back to chat-only mode when a model is conversationally useful but not tool-compatible.

Provider-facing tool schemas are also checked at graph construction time.
`providers/tool_schema.py` extracts each tool's effective JSON schema and applies
a transport-scoped compatibility policy. For Google/Gemini, it validates both
the source schema and the locked Google adapter's converted schema so every
array has usable typed `items`. Optional incompatible tools are omitted in
stable order; an explicitly selected incompatible tool produces a clear build
error. Other transports retain the original tool objects unchanged. Built-in
Gmail recipient arrays and Goal evidence/blocker arrays use concrete string
item schemas while validators preserve compatible legacy input forms.

Atlas Cloud is a first-class provider with provider id `atlascloud`, not a generic custom endpoint profile. `providers/atlascloud.py` owns the Atlas setup copy, auth mapping to `ATLASCLOUD_API_KEY`, live catalog fetch, provider-qualified model refs, chat/agent/vision capability classification, and filtering rules. Atlas chat and multimodal rows can appear in Brain and Vision Quick Choices when their capability snapshot allows that surface, while Atlas image-generation and video-generation rows are intentionally filtered out of chat, agent, and vision pickers for this phase.

Atlas uses the shared OpenAI-compatible transport, but endpoint-specific behavior is scoped by provider id. The transport keeps Atlas tool-call buffering, Claude-shaped stream/error normalization, native tool-history replay cleanup, and Atlas-specific timeout/error text out of OpenRouter, custom endpoints, and other OpenAI-compatible providers unless those providers explicitly opt into the same path.

The shared OpenAI-compatible transport separates a 10-second connect timeout,
10-second pool timeout, 120-second write timeout, and 900-second read-inactivity
timeout. `ROW_BOT_OPENAI_COMPATIBLE_READ_TIMEOUT` can replace only the positive
read limit; invalid, non-finite, zero, or negative values log a warning and use
900 seconds. A timeout or remote-protocol failure retries once only before the
first stream event. After any emitted event the error propagates without replay,
and cancellation is checked before a retry.
For an endpoint on this computer (`execution_location: "local"`: llama.cpp, LM
Studio, vLLM, SGLang, Run on this computer), the transport has Ollama's
protections (`providers/transports/local_silence.py`): a stream that receives
nothing for 600 seconds, or a non-stream request for its whole read timeout,
ends with a plain-words `LocalModelSilentError` and is never asked again, and
so does a reply that stopped at its length limit showing nothing. An empty
local stream is asked again without streaming only when the request carried
tools or none of its events could be read. Remote endpoints keep the behaviour
above. Use on a detected local server (Setup) runs the endpoint probe for the
chosen model in the background, as adding an endpoint by hand does.

Requesty is a first-class OpenAI-compatible provider with provider id `requesty`. `providers/requesty.py` maps Requesty's live `/models` response into Row-Bot model metadata, including `context_window`, `supports_tool_calling`, `supports_reasoning`, `supports_vision`, task, modality, and nested capability fields. Requesty rows use provider-qualified refs and are filtered so embedding, image, video, audio, moderation, realtime, and other non-chat rows do not appear as Brain or agent choices.

xAI has two explicit provider paths. The existing `xai` provider uses `XAI_API_KEY` for direct API access. The new `xai_oauth` provider represents xAI Grok subscription/OAuth access, stores Row-Bot-owned OAuth tokens through the provider auth store, reports token health and OAuth client-id status, and uses provider-qualified refs so OAuth-backed Grok rows never collapse into API-key xAI rows.

`providers/xai_oauth.py` owns the OAuth PKCE flow, token refresh, account/user/email hash metadata, model catalog reads, runtime availability checks, runtime and vision probes, and display-safe status. `providers/transports/xai_oauth_responses.py` adapts the xAI Responses-style runtime into the same chat/model construction boundary as other first-class providers. API-key and OAuth refreshes query `/models`, `/language-models`, and `/image-generation-models`. `providers/xai_catalog.py` merges those rows, hides unusable models, normalizes published image quality/resolution options, defaults, and valid combinations into `generation_parameters`, and preserves curated Grok chat and media entries when upstream catalogs omit expected rows.

Grok Imagine media is scoped through the provider/media layer instead of the chat model picker. `providers/xai_media.py` handles xAI image, video, and image-to-video request payloads with separate connect, pool, write, generation-read, and download-read deadlines, while `providers/media.py`, `tools/image_gen_tool.py`, and `tools/video_gen_tool.py` expose `grok-imagine-image`, `grok-imagine-image-quality`, and `grok-imagine-video` only on image/video surfaces when the relevant API-key or OAuth runtime is available. Image generation receives up to 600 seconds, refreshes OAuth once after a 401, and never retries a timeout whose provider-side completion is unknown.

ChatGPT / Codex is deliberately modeled as a subscription provider, not as another OpenAI API-key route. Direct Codex runtime requires Row-Bot's in-app ChatGPT device-flow sign-in so Row-Bot stores its own runnable OAuth tokens in the local OS credential store. Existing Codex CLI auth files can be referenced only as display-safe metadata: Row-Bot records that the external login exists, path/fingerprint metadata, and broad auth-file shape, but it does not copy runnable tokens from `~/.codex/auth.json`.

Codex runtime uses ChatGPT's subscription/internal Codex backend rather than the public OpenAI API. That means endpoint behavior, catalog shape, auth requirements, rate limits, and model availability may change upstream. When a ChatGPT / Codex model is selected, the current conversation plus model-visible tool context and tool results are sent to ChatGPT / Codex for that turn. Durable Row-Bot data such as memories, documents, files, and other conversations remain local unless explicitly included in the active conversation or surfaced by a tool result.

Claude Subscription is also modeled as a subscription provider, not as another Anthropic API-key route. It uses provider id `claude_subscription` and requires provider-qualified refs such as `model:claude_subscription:claude-sonnet-4-6`; bare `claude-*` ids continue to infer the existing `anthropic` API provider for backward compatibility. Direct runtime requires Row-Bot-owned Claude OAuth tokens or an explicit user import into Row-Bot. External Claude Code files, `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_AUTH_TOKEN`, and related Claude CLI state are discovery/import aids only and are not silently reused for runtime access.

Claude Subscription runtime uses Row-Bot's native Messages transport with OAuth bearer auth, streaming, image input, tool schemas, and tool-result replay through the normal Row-Bot agent loop. It never reads `ANTHROPIC_API_KEY`, never instantiates the Anthropic API-key runtime, and never falls back between the Anthropic API provider and the Claude Subscription provider. Row-Bot supports in-app Claude OAuth and explicit `claude setup-token` import as Row-Bot-owned auth paths; because public Claude subscription app access is still policy-sensitive upstream, this provider is treated as experimental and local-user-owned.

Claude Subscription's Settings card includes a runtime diagnostic that exercises native OAuth chat, a forced Row-Bot tool call, and tool-result replay. The diagnostic result is metadata-only state under `providers.claude_subscription.last_runtime_probe`; failed diagnostics downgrade only Claude Subscription readiness so an account/entitlement failure is visible without changing Anthropic API behavior. Claude Code `claude -p` remains part of the optional Claude Code Delegation workflow, not the Claude Subscription provider transport.

- **Dynamic model switching** — change the brain model from Settings or approved `row_bot_update_setting` calls; choices are validated against pinned local/provider Quick Choices, installed local models, and provider catalogs before saving
- **Per-thread, per-profile, per-child-run & per-workflow model override** — conversations, Agent Profiles, delegated child runs, and workflows can each run on a different model, with overrides persisted locally or snapshotted into the run
- **Quick Choices** — models pinned from the consolidated Models catalog appear in chat, workflow, channel, Designer, status-tool, and Vision pickers when their capability snapshot supports that surface
- **Live provider discovery** — provider catalogs can be refreshed from live APIs where supported; Atlas Cloud, MiniMax, Requesty, Codex, and other registered providers participate in targeted/scheduled refresh, xAI API-key and OAuth rows merge general, language, and image-generation endpoints plus exact generation-parameter metadata, and Claude Subscription/xAI Grok OAuth use live catalog reads only with Row-Bot-owned OAuth so API-key and subscription model paths remain distinct
- **Provider-scoped catalog credentials** — live refresh resolves the same provider secret source used by Settings and runtime construction, allowing provider-only key saves to populate catalogs without mirroring values into a legacy generic key slot
- **Provider-isolated catalog commits** — refreshes preserve last-known-good rows for failed, empty, or partially paginated providers, replace only successfully refreshed provider rows, and record live/cached/fallback provenance for Settings and diagnostics
- **Gemini tool-schema compatibility** — Google-bound tools are checked after the locked adapter conversion for typed array items and valid unions; optional incompatible tools are filtered, explicitly selected incompatible tools fail clearly, and non-Google transports remain unchanged
- **Prompt-cache gating** — `prompt_cache.py` applies Anthropic `cache_control` markers only to eligible stable system content for the direct Anthropic API and normalizes provider cache read/write token metadata for diagnostics
- **Capability-aware surface filtering** — catalog rows carry chat, agent/tool, vision, image, video, context, and provider provenance metadata; Brain, Vision, Image, and Video pickers each filter against the relevant surface instead of treating every remote catalog row as a runnable chat model
- **OpenCode native runtime** — Zen/Go are first-class provider entries whose live gateway rows use models.dev native transport metadata, including Google GenAI, rather than being forced through one generic compatible protocol; provider-isolated cached and static fallbacks keep restart and outage behavior deterministic
- **Provider-aware reasoning** — exact catalog/model metadata determines valid reasoning choices, per-thread selections are converted into native provider request fields, returned reasoning stays separate from answer text, and a rejected explicit value can fall back once to Provider default before output
- **Capacity-aware context management** — complete-input accounting and rolling compaction use native/catalog/observed capacity when available, local Ollama Auto targets 64K, custom endpoints require detected or declared capacity, exact advanced values are preserved, and an unknown non-custom remote model's 128K value is disclosed application authority rather than provider metadata
- **Local catalog accuracy** — installed Ollama chat models remain visible even when their family is newer than Row-Bot's curated tool/vision heuristics, while embedding-like local models are kept out of chat choices and Vision support is only inferred from known metadata/families
- **Native Ollama capability metadata** — `providers/ollama.py` gives an explicit
  `tool_calling` boolean first priority, otherwise consumes the `capabilities`
  list from Ollama's `/api/show` when present and treats `tools`, `vision`, and
  `thinking` as authoritative positive or negative evidence (a reported
  `thinking` model gets the Ollama reasoning control); curated family
  detection is used only when Ollama reports no capabilities, and then can
  only add Vision, never remove it
- **Ollama Cloud paths** — direct Ollama Cloud API keys and local daemon `:cloud` models are represented separately while sharing catalog normalization and display metadata; direct API errors are normalized into user-facing provider messages
- **Tool-support validation** — unsupported or uncertain local/custom models are warned about, can be probed with a real tool round-trip, and route to agent, chat-only, or blocked mode based on the result
- **Custom endpoint compatibility profiles** — OpenAI-compatible endpoints can use oMLX, LM Studio, vLLM, llama.cpp, LocalAI, LiteLLM, SGLang, or generic profiles to normalize message content, tool history, unsupported parameters, streaming behavior, reasoning replay, and bounded extra request JSON
- **Custom endpoint probes** — self-hosted/proxy endpoints can be probed for model catalog access, streaming deltas, tool-call round trips, native context metadata, and no-auth behavior; evidence is persisted against the exact tested model for later routing decisions
- **Configurable context window** — Auto/fixed local allocation and the optional advanced provider/custom cap are stored under policy version 3; exact 16,384–4,194,304 values survive round trips, actual model limits are still respected, override caches are invalidated when caps change, and custom caps remain Row-Bot planning limits rather than server reconfiguration
- **OpenAI-compatible timeout/retry contract** — phased connect/write/pool/read limits keep long generations alive without allowing connection setup to hang, and the single retry is restricted to failures before the first stream event so partial assistant or tool output is never replayed
- **Provider transcript hygiene** — provider-facing message histories are normalized to strip invalid tool calls, rewrite duplicate tool-call IDs, drop orphan tool results, flatten tool history for non-tool profiles, consolidate late system messages for Claude-shaped routes through OpenRouter/Requesty, repair Google reasoning blocks, and preserve or suppress reasoning fields depending on endpoint support
- **Local & provider indicators** — the UI clearly distinguishes downloaded local models, missing local models, and connected provider models
- **Provider vision detection** — provider models with image capability are detected and reused by the Vision feature when available; Atlas-hosted multimodal chat models keep Vision capability when metadata or curated provider-family rules support it, and xAI Grok OAuth can run a vision probe to confirm Grok image-input support before advertising Vision readiness

---

## Run On This Computer

Row-Bot runs models on this computer through any local runtime, with equal weight: Ollama, LM Studio, vLLM, a llama.cpp server of the person's own, and **Download with Row-Bot (llama.cpp)** (E1) for a person with none of them. The full review is `docs/LOCAL_RUNTIME.md`.

- **Finding servers already running** — only when Setup's **On this computer** opens (or **Check again**), `application/client_local_servers.py` asks 127.0.0.1 on each runtime's usual port with a 0.8 s timeout; Row-Bot's own port is never asked, nothing is polled in the background
- **Row-Bot's own download** — `src/row_bot/local_runtime/` fetches one official llama.cpp release build and one model file that fits the computer (Qwen3.8 27B at the quantization that fits the graphics card, or Qwen3.5 9B or 4B), only after the person presses a button that names the size, into the data folder's `runtimes/llamacpp/` and `local_models/`; neither ships in the installers or Row-Bot's environment
- **The server** — a loopback `llama-server` behind the `llamacpp` endpoint, started and stopped with Row-Bot; it imports nothing from Learning

## Embeddings & Vector Indexing

Embeddings are configured separately from chat models so users can choose the privacy/performance tradeoff that fits document search, memory recall, and knowledge graph rebuilds.

- **`embedding_config.py`** — persists the selected embedding provider, model, dimension metadata, and privacy-related settings
- **`embedding_providers.py`** — normalizes local and cloud embedding backends behind one interface used by document search, memory recall, and graph/vector rebuilds
- **Local choices** — Qwen3 0.6B, Nomic Embed Text v1.5, and Mixedbread Embed Large v1 are explicit local-cache choices; Mixedbread is the reviewed default
- **Cache-only normal runtime** — local provider construction resolves a cached Hugging Face snapshot with the same GGUF, ONNX, and OpenVINO ignore filters used by explicit download and passes local-only loading flags, so recall, indexing, status checks, startup, and normal background work cannot trigger a surprise download or select a differently shaped snapshot
- **Explicit download/repair** — only the Settings download or repair action permits a remote snapshot fetch; status probes distinguish cached, missing, loading, failed, and ready states without starting a network call
- **Shared asynchronous load** — concurrent recall callers share one background provider build; the first caller receives one bounded grace wait, later callers reuse the same state, and a completed load becomes available without rebuilding
- **Failure cache and fallback contract** — missing, failed, and timeout conditions raise structured `LocalEmbeddingUnavailable` codes, fail fast on later callers, and let memory/document/workflow retrieval continue through bounded non-semantic paths
- **Cloud option** — cloud embeddings can be enabled explicitly in Settings and show privacy copy because document or memory text is sent to the chosen embedding provider
- **Stale-index detection** — vector stores record embedding provider and dimension metadata so Row-Bot can detect when a document or memory index was built with a different embedding configuration
- **Memory vectors embed meaning only** — a memory's vector and its coverage hash come from its type, name, description, aliases and tags; properties (provenance, status, review flags, edit stamps, evidence) stay out, so a property-only edit never re-embeds. Vectors from before this (text version 2, properties included) keep serving search and are refreshed in bounded batches while the app is idle (`refresh_semantic_vectors`, from the idle memory extraction run), or when the memory's meaning next changes
- **Delta memory vector generations** — a single memory save or removal publishes a delta over the selected complete generation: it writes only the rows added since that base and lists the base rows it replaced or removed, instead of rewriting every segment. Selection and crash safety are unchanged (a new immutable generation chosen in one SQLite transaction); the base is kept while a kept generation reads it, and once the delta passes its bound (1/8 of the base, 256–2,000 rows) the next publish is complete again
- **Document shard metadata** — every published document shard records the active provider/model/dimension identity; incompatible shards remain visible to health diagnostics but are excluded from retrieval until rebuilt
- **Memory release** — heavy document and extraction jobs release cached embedding resources after use to reduce long-session RSS growth
- **Settings integration** — embedding provider controls live in the model/settings surfaces without overloading the chat model picker

---

## Voice Input & Text-to-Speech

Row-Bot has two voice paths: a local STT/TTS loop for privacy-first dictation
and playback, and a realtime voice runtime for lower-latency conversational
sessions with provider-backed events and action handling. Talk and Dictation
each use their selected local engine, faster-whisper or the explicitly
installed FunASR/SenseVoice runtime, from cache only.

- **Toggle-based voice** — simple manual toggle to start and stop listening, no wake word required
- **Classic local pipeline** — stopped -> listening -> transcribing -> muted state transitions keep manual speech input explicit and gate the microphone during playback
- **Local speech-to-text choices** — faster-whisper (tiny/base/small/medium,
  CPU-only int8) remains the default, while SenseVoice Small can be selected
  independently for Talk and Dictation and is applied by `VoiceCoordinator`
  before the local microphone service starts
- **Explicit SenseVoice installation** — `voice/local_provider.py` exposes
  package, platform, model-missing, model-invalid, and ready states without
  importing heavy modules or downloading during probes; only the guarded Voice
  settings action requests the approximately 940 MB ModelScope snapshot
- **Contained offline inference** — only a complete snapshot containing the
  required config and model files under `cache/sensevoice` is accepted and
  persisted in `voice_settings.json`; FunASR receives the verified local path,
  `device="cpu"`, and `disable_update=True`
- **Platform and disclosure boundary** — Intel macOS remains on Whisper because
  matching CPU PyTorch/Torchaudio wheels are unavailable. Before
  install, the UI shows the size and links the Apache-2.0 model license on
  ModelScope; audio and prompts are never sent. ModelScope's SDK sends its own and
  Python's versions, the system's version and the processor, with a new session ID
  for each request
- **Neural TTS** — high-quality text-to-speech via Kokoro, fully offline
- **10 voice options** — US and British English, male and female variants
- **Streaming TTS** — responses are spoken sentence-by-sentence as they stream in
- **Mic gating** — microphone is automatically muted during TTS playback to prevent echo and feedback loops
- **Realtime voice runtime** — `voice/runtime.py`, `voice/client_realtime.py`, and provider adapters coordinate low-latency sessions separately from the classic text-turn pipeline
- **Provider abstraction** — realtime voice providers share a base contract for session setup, input/output events, speech status, and shutdown; OpenAI realtime and local-provider scaffolding are represented through the same runtime boundary
- **Agent bridge** — `voice/agent_bridge.py` maps realtime voice events into Row-Bot agent actions without letting the voice client bypass tool, approval, or runtime readiness policy
- **Voice actions** — `voice/actions.py` keeps action dispatch explicit so voice sessions can request supported app actions through controlled handlers
- **Speech policy** — `voice/speech_policy.py` turns a response into short speakable text and points to the app for the rest
- **Browser-local remote path** — the React client captures microphone audio only in the authenticated browser (Talk and Dictation), while `voice/browser_local.py` validates/decodes it, transcribes it with the selected speech-to-text provider, and returns session-scoped speech output without starting the host device microphone service; non-local browser capture requires HTTPS
- **Provider selection** — `voice/providers.py` resolves the speech-to-text provider for Dictate or Talk and the speech output provider from Voice settings on every request, so a changed model, Whisper size, SenseVoice install, or Kokoro voice applies to the next utterance or reply without a restart. A provider that is not ready reports its own error code; Row-Bot never substitutes another provider. Speech output is `SynthesizedSpeech(audio, content_type)`, validated against an allowed audio type and signature before it reaches the browser; no provider plays through host devices, and Settings' **Test voice** plays its fixed phrase in the requesting browser

---

## Shell Access

- **Full shell access** — the agent can run shell commands on your machine through natural conversation
- **Persistent sessions** — `cd`, environment variables, and other shell state persist across commands within a conversation; each thread gets its own isolated shell session
- **3-tier safety classification** — commands are classified as safe, moderate, or blocked before execution
- **Safe commands run instantly** — read-only operations like `ls`, `pwd`, `cat`, `git status`, or `pip list` execute without interruption
- **Dangerous commands require approval** — destructive or system-modifying commands trigger an interrupt so you can accept or reject them
- **Blocked by default** — high-risk commands like `shutdown`, `reboot`, or `mkfs` are rejected outright
- **Private data folder** — a command that names Row-Bot's data folder (its path in any common spelling, `~`/`$HOME`/`%USERPROFILE%` forms, a `.row-bot` segment, or `ROW_BOT_DATA_DIR`) is refused in every approval mode without asking, and the file tools refuse paths inside it; **Settings › System › Advanced** can let the agent read it, and then each such command asks, even in Auto (Block still refuses it)
- **Background safety integration** — a workflow's shell commands are classified and gated exactly as a chat's, at its approval level; dangerous commands remain blocked
- **Inline terminal panel** — command output appears in a collapsible terminal panel in the chat UI with clear and history controls
- **History persistence** — shell history is saved per thread in `~/.row-bot/shell_history.json`
- **Stop propagation** — shell execution uses `process_cancellation.py`, so cancelling the owning generation terminates the command process group and returns a stopped result without losing persistent-session bookkeeping
- **Detached-child completion** — stdout/stderr use file-backed capture so a
  background process intentionally launched by the direct shell command cannot
  hold the command's pipes or session lock open after the launcher process exits
- **PowerShell result fidelity** — a PowerShell error record forces a nonzero
  result even when a later statement succeeds, native process exit codes remain
  authoritative, and ordinary warnings do not turn a successful persistent
  session command into a failure

---

## Browser Automation

Browser Automation is owned by the `browser/` package. `browser/service.py`
owns task/page/context lifecycle and action dispatch, `browser/observation.py`
owns exact ephemeral handles and bounded projection, `browser/runtime.py` owns
the Playwright/Chromium contract, `browser/policy.py` owns destination and
consequence checks, and `browser/history.py` owns redacted persistence.
`tools/browser_tool.py` is the model-facing adapter rather than the runtime
owner.

- **Full browser automation** — the agent can navigate websites, click elements, fill forms, scroll pages, and manage tabs in a real, visible Chromium window
- **Shared visible browser** — runs with `headless=False` so you can see what the agent is doing and intervene when needed
- **Persistent profile** — cookies, logins, and local storage survive across restarts in `~/.row-bot/browser_profile/`
- **Snapshot-safe observations** — the public Playwright collector retains exact ephemeral element handles and returns opaque task/page/context/navigation/snapshot tokens; it never writes reusable reference attributes into the page, and stale, detached, or drifted targets fail before dispatch
- **Bounded semantic projection** — validates at most 1,000 interactive handles / 1 MiB with 512-character fields, then projects at most 160 controls / 32 KiB while recording received, retained, filtered, and projected counts; input values remain hidden
- **Snapshot compression** — older browser snapshots are compressed to short stubs while the latest state remains detailed
- **7 browser operations** — navigate, click, type, scroll, snapshot, back, and tab management
- **Task/page ownership** — each chat thread or background workflow gets its own task-owned page; popups inherit ownership only from a recognized opener, another thread cannot enumerate, switch, or close them, and pages are cleaned on thread deletion, workflow completion, or bounded terminal-task eviction
- **Navigation policy** — destinations are normalized and checked before navigation, keeping blocked schemes and out-of-scope redirects from silently broadening the browser task
- **Consequence policy** — browser mutations share approval/consequence classification with other action tools, while observations and reversible navigation remain distinct
- **Approval-bound exact target** — an approval stages one exact task/page/snapshot/element target, re-proves only that target after the decision, and completes the approved action in the same tool invocation; the decision cannot authorize a different ref
- **Redacted durable history** — typed values and sensitive action payloads are omitted from browser history and tool-trace persistence; the active accessibility snapshot remains model context rather than an audit copy of secrets
- **Live takeover state** — browser tasks use the shared live-control view model for Stop, user takeover, and resume/done state without merging the browser DOM engine with native Computer Use
- **Version-owned runtime** — Python Playwright `1.62.x` records its exact Chromium revision in an atomic managed-runtime manifest; an explicit install uses the current Python interpreter, validates an offline data page, preserves the previous candidate for rollback, and never downloads during Browser startup
- **Bounded launch fallback** — read-only channel discovery selects installed Chrome/Edge without probe launches; a real selected-channel failure falls back once to an already-ready, version-matched managed Chromium
- **Conditional observations** — navigation, scrolling, and tab changes return one observation; type without submit and non-navigating clicks return a compact shared receipt, with no automatic screenshot, Vision call, fixed sleep, or general `networkidle` wait
- **Deterministic recovery** — a context/browser failure invalidates every task page and observation before one bounded restart; actions are not recursively replayed when their effect is unknown
- **Generation cancellation** — browser operations check the active cancellation scope before and during blocking work so Stop can abandon the current action without affecting tabs owned by other threads
- **Separate engine** — Browser retains its own pages, profile, runtime, history, refs, and recovery service; native computer use has its own session and tool

---

## Native Computer Use (Beta)

Computer use is a separate native-desktop engine for Windows and macOS: Row-Bot
works in an app on this computer with the real mouse and keyboard while the
person watches. It does not reuse the browser's profile, and it does not turn
the reviewed Cua Driver into a general MCP server. The accepted dependency,
telemetry and security decision is documented in
[`COMPUTER_USE_SECURITY.md`](COMPUTER_USE_SECURITY.md).

- **One small tool** — `tools/computer_use_tool.py` exposes `computer` (screenshot, click, double-click, right-click, type, key, scroll, drag, wait, open_app, list_apps; `x`/`y` in the latest screenshot, `to_x`/`to_y` for a drag, `text`, `keys`, `scroll`, `seconds`, `app`) and `computer_record` (a video of the whole screen), independently of the selected chat/agent provider. Results are plain text under about 1 KB: what the action did, the window, and its controls with their positions
- **Screenshots to the model** — a model that sees images gets the window's picture after each action (`browser/model_view.py`, memory only, latest only) and checks it itself; password, code and card fields are covered. Models without vision get a longer controls list. There is no separate Vision step and no verdict: an action reports what it did
- **Exact coordinates** — `computer_use/screen.py` scales Cua's window picture once more for the model (at most 1280×800). On Windows, Cua maps a picture point 1:1 from the window's frame, which misses on a window Windows stretches for its display (a DPI-unaware app at 150 % draws itself smaller in the corner of Cua's picture); `computer_use/display.py` reads the window's rectangle, frame and DPI against its monitor's (per-monitor DPI aware for the call), so Row-Bot shows the model the part the window drew, maps the model's point to the true screen point itself, and hands Cua the picture point Cua sends there. After a click the pointer must be on that point, or the result says the click may have landed elsewhere. On macOS a point maps back by one ratio. Controls map from screen coordinates into the picture by the inverse mapping
- **Private Cua client** — `computer_use/client.py` starts the reviewed Cua Driver over private stdio MCP using exact platform profiles (`mcp` on Windows, `mcp --direct` on macOS), allows only reviewed tool names, removes embedded/liveness environment state, disables upstream update checks, and never registers the process in the external MCP catalog; diagnostics use the same client profile
- **Pinned runtime manifest** — `computer_use/cua_runtime_manifest.json` records Cua Driver Rust 0.20.0, its signed upstream tag/commit, full-archive URLs, executable candidates, telemetry contract, and SHA-256 values for Windows x86-64, Windows ARM64, and macOS universal
- **Explicit verified install** — `computer_use/readiness.py` downloads only after a user Install/Repair action, verifies the selected asset before safe extraction, writes a private runtime manifest under `runtimes/cua-driver/`, and never invokes Cua's installer or updater
- **Mandatory disclosure gate** — every executable resolution/start path requires the current Cua telemetry notice version in `computer_use_settings.json`; Cancel removes acknowledgement and disables the native tool
- **Third-party telemetry boundary** — the reviewed Cua 0.20.0 telemetry uses pseudonymous installation/process-session identifiers and bounded product, platform, client, tool/outcome, duration/output, aggregate session/modality/config/cursor/recording, permission, and lifecycle categories sent to Cua's EU PostHog endpoint. Its tagged event builders do not receive prompts, tool arguments/results, typed text, screenshots, accessibility trees, app/window names, URLs, paths, raw configuration/cursor values, or raw errors. Cua telemetry is not Row-Bot telemetry; Row-Bot's only first-party telemetry is install stats (`install_count.py`)
- **One session, in view** — `computer_use/service.py` gives one chat's turn the computer at a time (an interactive local chat only), brings the chosen window to the front and acts on it with Cua's foreground (real) input. When Windows keeps another window in front (a locked screen), nothing is clicked or typed
- **The Stop bar** — `computer_use/control_bar.py` runs a small always-on-top window in a helper process: "Row-Bot is using Microsoft Edge · Stop (Esc)". Esc or Stop end the turn as the chat's Stop does. It hears the person's own mouse and keyboard (Windows: low-level hooks with the injected-input flag; macOS: the HID idle time and key state), and the next action asks "Carry on?" on a question card instead of going on; nothing is replayed
- **Asking first (D19)** — `computer_use/policy.py`: the first use of each app in a chat; paying, buying, booking with a charge, sending, posting, deleting files and system settings (the control under the pointer, the app, and what a key does there), through the shared approval levels. Row-Bot never types into a password, code or card field; terminals, password managers, Row-Bot itself, protected system screens and the keys that open other apps stay off limits
- **In the chat** — `application/client_computer_controls.py` and the client's `ComputerStep` show "Using Microsoft Edge", what Row-Bot just did, a live picture (memory only) and Stop, on this computer's desktop app only; approval cards show the window with a ring where Row-Bot will click
- **Ephemeral privacy** — pictures are not written to media, checkpoints or logs; typed values are excluded from logs, histories, tool traces, approval payloads, memory, and durable state

---

## Payments (Preview)

Payments lets Row-Bot pay a shop for the person, only with their OK and within limits they set. It is in a Row-Bot started with `ROW_BOT_PAYMENTS_PREVIEW=1`, and then only once the person turns it on. The person's page is `docs-site/docs/settings/payments.mdx`; the code is `src/row_bot/payments/`.

- **Holds nothing** — Row-Bot never sees or keeps card or bank numbers and holds no money; it pays on the shop's own page (the person picks or enters the card there) or through Link by Stripe's one-time cards, approved in the Link app
- **The person's own call** — every payment that no allowance covers shows Row-Bot's own payment card, which only the person approves, in Row-Bot's own app (`person_only`, `app_only`): no level, reviewer or chat app approves one, and a model-drawn surface can never answer it
- **Limits and allowances** — `policy.py`: a monthly limit, a never-pay list, and allowances for one shop up to an amount, for a time the person chooses; a higher total, a changed shop address or the monthly limit asks again
- **Never twice** — the money model and `payments.db` keep each payment's state (paid, not paid, not sure it went through), so a payment that may have gone through is never sent again without the person checking
- **Pause** — **Pause payments** stops every payment not yet sent at once; only the person resumes

## Google Calendar

The Calendar tool keeps Google OAuth and operation policy in Row-Bot while
treating Google client objects as request-scoped resources. This avoids sharing
non-thread-safe discovery clients when an agent or ToolNode fans out operations
within one turn.

- **Request-scoped services** — every search, create, update, move, delete, or bulk-create invocation constructs an independent Calendar service from the current credential snapshot
- **Single-flight token refresh** — concurrent callers coordinate one OAuth refresh and save the refreshed token before building their request-scoped services; Gmail and Calendar share one Google sign-in kept only in the system keychain (`account_tokens.py`)
- **Mutation serialization** — writes are ordered inside the process so same-turn fan-out cannot race duplicate checks or issue overlapping mutations through shared state
- **Native bulk create** — `create_calendar_events` accepts ordered event inputs, performs duplicate-safe creation, preserves result order, and returns structured success or partial-failure records
- **Ambiguous timeout reconciliation** — create operations derive a stable correlation marker and search for a backend-committed event after a timeout before deciding whether to retry, preventing duplicate calendar entries
- **Bounded retries** — transient SSL and Google backend failures retry with fresh service instances; permanent errors are returned once in structured form
- **Typed operation contracts** — schemas cover calendar selection, timezones, attendees, conference data, notification behavior, update/move/delete fields, and destructive-operation classification
- **Concurrent regression coverage** — deterministic tests exercise parallel reads, eight-way create fan-out, token refresh, transient retries, committed-timeout reconciliation, request scoping, and ordered bulk partial failure

---

## Vision

- **Camera analysis** — capture and analyze images from your webcam in real-time
- **Screen capture** — take screenshots and ask questions about what is on your screen
- **Image file analysis** — analyze workspace image files by path without needing a camera or live capture
- **Configurable vision model** — choose from pinned local or provider-capable Vision Quick Choices, including ChatGPT / Codex, Claude Subscription, and xAI Grok OAuth rows whose catalog metadata or runtime probes report image input support
- **Camera selection** — pick which camera to use when multiple devices are present
- **Inline image display** — captured and workspace images are shown inline in chat
- **Provider vision support** — provider models with image capability are auto-detected and work alongside local vision models; Quick Choice refresh preserves provider-specific Vision metadata instead of downgrading rows through generic text-only heuristics, and xAI Grok OAuth can record a provider-specific vision probe result
- **Atlas Cloud vision boundary** — Atlas-hosted multimodal chat models can be used for Vision when classified as image-capable, but Atlas image-generation and video-generation catalog rows are not exposed through Vision or Brain model surfaces
- **Media-model boundary** — Grok Imagine image/video rows are kept on Image and Video surfaces, not Vision or Brain surfaces, even when they come from the same xAI account
- **Computer use pictures** — native computer use sends the window's picture to the chat model itself when that model sees images; there is no separate Vision step

---

## Workflows & Scheduling

A workflow is a chat that runs on its own (F31). Each run sends the workflow's message to its own conversation as a chat turn the server starts, the way a goal continues, so it has every tool a chat has, tool search, the conversation's approval level, the same approval cards and Stop. APScheduler, Run now, a webhook or another workflow finishing starts a run.

### Core Engine

- **Runs are chat turns** — `workflow_turns.py` starts a run's first message through `conversation_followups`; each further message is a turn of its own after the one before completes. When the last turn ends the run takes its outcome from what its outbound tools returned (never from the model's words): completed with the action's link, `unsure` when a tool couldn't confirm, `denied` when the person said no, `failed` with the reason
- **One ongoing conversation** — every run is a dated turn ("Scheduled run · 26 Oct, 08:00") in the workflow's own conversation, so a run can see what earlier runs found
- **Retries without repeats** — a turn that fails on a passing problem is tried again after a wait (twice at most, longer for a provider limit that says when it resets), never once the run has acted outside Row-Bot
- **Waiting and replacement** — a turn paused on an approval card marks its run `waiting`; a new run replaces one still waiting (`expired`) and withdraws its card, so an old action can't go out late; a run that starts while the one before is still working is `skipped`
- **No step limit** — a turn goes on while it makes progress; the repeat check stops one that is stuck, and a 1,000-round safety ceiling ends a turn asking "Keep going?"
- **SQLite schema recovery** — `tasks.py` validates the workflow database schema before use, repairs partial schemas in place, backs up and recreates corrupt DBs, and retries schema-related operations once after repair
- **Step migration** — workflows saved with the old step pipeline become messages on upgrade (`messages_from_steps`); the step tables are dropped and their pending approvals cancelled
- **7 schedule types** — `daily`, `weekly`, `weekdays`, `weekends`, `interval`, `cron`, and one-shot `delay_minutes`; `task_create` and `task_update` also take `run_at`, one future local date and time stored as a one-off run
- **Template variables** — messages can use `{{date}}`, `{{day}}`, `{{time}}`, `{{month}}`, `{{year}}`, and `{{task_id}}`
- **Per-workflow model/profile override** — each workflow can use its own model and Agent Profile; a profile lists no tools
- **Channel delivery** — workflow output can inherit the workflow-level default delivery channels or use a per-workflow override via `delivery_channel` and `delivery_target`; web-app run status is always preserved
- **Notify-only mode** — reminders skip the agent turn and just send notifications
- **Webhook triggers** — workflows can be launched by HTTP webhook with per-workflow secrets
- **Completion triggers** — one workflow can trigger another after finishing
- **Approval level** — Block (`block`), Ask (`approve`), Auto (`auto`, model-reviewed against the workflow's own messages) and Hands-off (`full`, chosen by the person), as in a chat, plus the workflow's "Always ask me" apps
- **Agent-run promotion** — completed child-agent runs can be promoted into disabled manual workflows, preserving the original objective, context summary, profile reference, model override, and approval mode so the workflow can be reviewed before scheduling or enabling

### Workflow Builder UI

- **Messages** — a workflow is one message or a few, reordered by drag or the arrow keys, with `{{` inserting the date
- **Delivery defaults UI** — the Workflows panel exposes a compact default-delivery selector; workflows tied to default update when the global default changes, while explicit overrides remain untouched

### Approval System

- **Same cards as a chat** — a workflow run's approval is its conversation's card, with the full action (a post's text and account, an email's recipients and body), answered in the conversation or from the attention indicator and Overview's Needs you, whose Review opens the card
- **Sidebar badge** — pending approvals surface as a badge and quick actions above the thread list

### Existing Features

- **Always-background execution** — workflows run without blocking the main chat UI
- **Pre-built templates** — seeds five disabled one-message starter workflows; nothing is scheduled or run until the user enables it. The Workflows library's **Start from a template** (`integrations/workflow_templates.py`) creates a one-message scheduled workflow switched off, in Ask approval mode, and offers Connect when the app it names is not connected yet
- **Home screen dashboard** — Workflows and Activity tabs show tiles, upcoming runs, run history, channel status, pending approvals, extraction journal, and dream journal
- **Persistent run history** — execution history survives workflow deletion for auditability
- **Monitoring / polling** — interval schedules plus a message that says what to do in each case support ongoing monitors like price checks or release watchers
- **Stop / cancel support** — running workflows can be stopped from their conversation, the activity panel, or the workflow card

---

## Designer Studio

Designer Studio is Row-Bot's dedicated visual-authoring subsystem. It spans five distinct **project modes**, a sandboxed interactive runtime, an authoring guardrail stack, and a mutation-reviewable tool surface for editing projects turn over turn.

### Project Modes

Every project is created in one of five modes. Each mode carries its own canvas presets, template gallery, prompt budgets, critique rules, runtime behavior, and export targets.

- **`deck`** — traditional slide decks; 16:9 canvas; ≤5 bullets per slide; PPTX export via `python-pptx` preserves editable text runs, images, and charts
- **`document`** — long-form report / one-pager pages; A4 or letter canvas; 130–160 words per block; PDF export is the primary delivery format
- **`landing`** — interactive marketing landing pages; vertical scroll canvas; CTAs and multi-section hero / feature / pricing layouts; published as interactive HTML
- **`app_mockup`** — multi-screen app prototypes; route-aware navigator so the agent can define screens and declarative navigation between them; runtime bridge turns link / button clicks into in-preview route changes
- **`storyboard`** — motion / ad storyboards; limited to 3–4 blocks per frame to avoid cropping; pairs naturally with the video generation tool for per-frame motion references

### Interactive Runtime

Interactive modes (`landing`, `app_mockup`, `storyboard`) do **not** allow free-form `<script>` from the agent. Behavior is expressed declaratively via `data-row-bot-action` attributes and interpreted at runtime by a sandboxed bridge.

- **`designer/runtime/` package** — loads per-project runtime state, resolves route / screen navigation, handles state toggles, controls media playback, and dispatches declarative actions to real DOM operations inside the preview iframe
- **Declarative action grammar** — `data-row-bot-action="navigate:screen-id"`, `data-row-bot-action="toggle:state-key"`, `data-row-bot-action="play:asset-id"`, etc. — the agent authors intent, the runtime executes it safely
- **Shared preview + publish runtime** — the same runtime powers editor preview, presenter mode, and published share links so interactive projects behave identically in all three surfaces

### Project Model & Storage

- **Multi-page / multi-screen projects** — each project stores a page list, canvas dimensions, aspect ratio, mode, title metadata, notes, brand settings, and (for app mockups) a route map
- **Saved designs** — a conversation creates a design through Add resource (or the agent's `create_design`), and **Add resource › Open saved** reopens an existing one in any conversation
- **Canvas presets and resizing** — projects can be resized after creation; mode-appropriate presets are offered up front
- **Reference storage** — uploaded briefs, screenshots, and source material are stored as reusable references so future designer sessions can reopen them without reuploading
- **Asset-backed media** — project HTML stores media as `asset://<asset-id>` references rather than brittle placeholder tokens; `designer/render_assets.py` normalizes legacy refs, preserves `data-asset-id`, and hydrates assets for preview, presentation, export, and published output
- **Persistent asset storage** — designer assets live on disk under `~/.row-bot/designer/assets/`; projects and references are stored separately
- **Windows-safe writes** — `designer/storage.py` uses temp-file + replace semantics with retry logic to avoid broken saves on Windows file locks
- **Ownership-aware deletion** — deleting a Designer conversation clears only
  its thread binding and cached session while retaining the project. The
  design panel's **Delete design…** (`application/conversation_resource_commands.py`)
  is refused while a conversation using the design is running; otherwise the
  design first leaves every conversation that uses it, then its project JSON,
  pages, versions, assets, references, published HTML, and cached session go.
  No conversation is deleted, and if some files remain the design stays in
  Open saved so deleting it again finishes. Undo on the "Created design" card
  removes only a design this conversation created and nothing else uses

### Editor & Authoring

- **Design panel** — a design opens in a panel beside its conversation (`frontend/src/features/panels/`) with a page strip, preview, and controls; the conversation is the assistant chat
- **Surgical tool surface** — the designer tool can set, update, add, move, duplicate, and delete pages / screens; move, replace, restyle, and remove individual elements; refine-text-in-place (shorten / expand / simplify / rewrite); insert reusable components; update brand settings; and resize projects
- **Setup flow** — the creation flow captures mode, format, audience, tone, and source brief before generating an initial draft
- **Typed image slots** — templates declare expected image slots by semantic role (hero, thumbnail, icon, background, etc.) so generated imagery lands in intentional places with appropriate aspect ratios
- **Reusable components** — curated insertable blocks like heroes, stat bands, timelines, testimonials, pricing sections, and app shells accelerate common layouts
- **Authoring guardrails** — mode-specific content budgets, no-decorative-overlap rules, horizontal button-row rules, and slot-typed imagery are encoded in `designer/prompt.py` so the agent produces layout-clean output on first draft

### Critique & Repair Loop

- **`designer/critique.py`** — runs deterministic checks for overflow, card-heavy sections, contrast, hierarchy, readability, and spacing on any page
- **Mandatory post-edit critique** — the designer tool automatically critiques after each structural change and applies safe repairs before returning control to the agent
- **Repair operations** — deterministic, side-effect-scoped fixes (e.g. trim overflowing blocks, drop redundant bullets, fix contrast, respace buttons)
- **Review dialog** — a mutation diff view shows exactly what the agent changed on each turn, per page, so the user can accept, revert, or spot-check without hunting through the project

### AI Content

- **AI image generation** — generate slide / page imagery directly inside the designer workflow, routed into typed image slots
- **AI video generation** — storyboard frames and landing hero videos can be generated via the `video_gen_tool` and referenced as `asset://` media
- **Chart insertion** — create charts from inline CSV and place them in a page layout
- **Speaker notes** — generate and persist notes for presenter use

### Presentation, Sharing & Export

- **Presenter mode** — the React panel presents a deck with speaker notes
- **Export pipeline** — the exact `browser/runtime.py` Playwright-matched Chromium drives raster, HTML, PDF, PNG, and screenshot-backed PPTX work without a hidden install or `networkidle` dependency; `python-pptx` retains editable PPTX output and `weasyprint` remains available where appropriate
- **Published share links** — self-contained interactive HTML (with runtime bridge) is mounted under `/published` for direct sharing

---

## Developer Studio

Developer Studio is Row-Bot's code-workspace subsystem. It is not a full IDE; it is a Codex-style agent workbench for connecting local Git repositories, reviewing code, making scoped edits, running tests, preparing branches/commits/PRs, and keeping the user in control through approval modes and an inspector.

### Workspace Model

- **`developer/` package** — owns workspace storage, Git helpers, worktree allocation, runtime profiles, approval policy, sandbox state, tool context, todos, change ledger, inspector snapshots, GitHub helpers, and UI
- **Explicit repo linking** — users open an existing local repo or clone into a folder they choose. Row-Bot stores a workspace link and metadata, not a copy of the repo in app data
- **Child folder registration** — `delegate_work(developer_workspace_path=...)`
  can register one existing local folder and assign its resulting Developer
  workspace id only to that child; missing folders and simultaneous id/path
  inputs fail before a run is created
- **Folder-scoped writer ownership** — Agent Run write locks key on the assigned
  Developer workspace, so distinct folders permit independent parallel writers
  while the same folder retains one writer and a shell CWD change has no effect
  on the lock boundary
- **Code threads** — Developer conversations are tagged as code threads and reopen directly into Developer Studio with the associated workspace context
- **Developer worktrees** — `developer/worktrees.py` allocates durable Git worktrees for threads, child-agent runs, and workflow runs, tracking owner kind/id, project workspace, worktree workspace, branch name, base branch/commit, cleanup state, metadata, and failure preservation in `tasks.db`
- **Worktree seeding** — worktrees can start from the current staged/unstaged/untracked state or from the last commit; seed application uses binary Git patches and safe untracked-file copying while requiring a real repository root
- **Deletion and recovery ownership** — conversation cleanup never deletes the
  linked repository or user-selected folder. It removes only a safe clean
  managed worktree, retains dirty worktrees as recovery workspaces with their
  branch/repository intact, and retains a clean worktree when its Docker shadow
  sandbox contains unimported changes
- **Workspace context injection** — Developer turns receive compact hidden context with repo path, branch, dirty state, remote URL, top-level files, approval mode, execution mode, shell guidance, and sandbox state
- **No user-message leakage** — Developer context is injected as model context and is not rendered as part of the visible user message

### Approval Modes & Tooling

- **Mode-specific policy** — read-only, ask-before-changes, auto-edit, and agent-run modes control file writes, shell commands, Git operations, commits, pushes, and PR preparation
- **Native Developer tools** — `tools/developer_tool.py` exposes workspace-scoped operations for repo info, file listing, reads, search, git status, diffs, todos, detected tests, shell commands, patch preview/apply, file writes, branch create/switch, commit, push, pull request creation, fast-forward merge, sandbox imports, and safe revert of agent-owned changes
- **Command classification** — `developer/runtime.py` lets only known read-only commands (git status/log/diff/show, branch listing, `ls`, `cat`, `rg`, `grep`, version checks) run without approval; anything else that runs code (`python script.py`, `node`, `npm test`) is a `run_command` action that asks in Ask, runs in Auto, and is refused in Block, and substitutions inside quotes no longer hide code. Install, network, delete, commit, push, and PR actions keep their own classes, and detected test commands run without asking only in the Docker sandbox
- **Approve the rest** — `application/approval_grants.py` lets one answer on an approval card cover later actions of the same reviewed, local, repeatable kind (sandbox imports, edits, branch, commit, detected tests, ordinary Developer commands) until the turn ends; pushes, pull requests, merges, reverts, deletes, installs, network access, the Shell tool and the Custom Tool Builder ask every time, the button is offered only on a normal chat's approvals, and grants live only in memory for one conversation
- **Check results** — `developer/check_results.py` keeps the last result of each detected test/lint/typecheck command the agent ran this session, so the Checks view reflects agent runs as well as reviewed processes
- **Shell remains available** — Developer-native tools are preferred for repo work, but shell is still available for legitimate project commands and follows Developer approval policy
- **Shared checkpointed work budget** — Developer turns use the application-wide model-iteration setting and preserve workspace state, todos, and diffs when a budget or fallback framework guard ends the turn, so the user can continue from the current checkpoint
- **Tool guide and skills** — the Developer tool guide plus Developer coding/review/PR/custom-tool skills are injected for Developer context without bloating normal chat by default

### Inspector & Live State

- **Developer Inspector** — the right-side inspector shows Overview, Safety Policy, Sandbox, Todos, Changes, Files, Agent Changes, Tests, and GitHub/PR sections
- **Debounced snapshots** — `developer/inspector_snapshot.py` builds lightweight snapshots that the UI can apply without fully rebuilding the chat transcript
- **Resizable panel** — the inspector can be widened for diffs, files, and test output
- **File tree** — Files render as a repo tree instead of a flat list, with generated/build/cache paths filtered out
- **Change ledger** — `developer/change_ledger.py` tracks agent-owned edits, line counts, diffs, and revert eligibility
- **Todo persistence** — `developer/todos.py` stores visible coding plans so long-running work can show current, pending, and completed steps

### Docker Sandbox

- **Execution modes** — Local runs commands in the selected repo folder; Docker Sandbox runs commands in an isolated shadow copy
- **Persistent sandbox container** — `developer/sandbox_runtime.py` manages a per-workspace container and shadow workspace so repeated commands share sandbox state until rebuilt or cleaned
- **Import-gated edits** — sandbox changes become pending patches and only modify the real repo after explicit import; `developer_import_sandbox_changes` applies all of a conversation's pending changes together, oldest first, after one **Apply the sandbox changes?** approval
- **Network policy** — Docker Sandbox supports network off, ask, or on. Network/package-install attempts are blocked early when network is off and approval-gated when policy requires it
- **Image selection** — workspaces can choose a Docker image; changing the image cleans the sandbox copy before the next Docker command
- **Local fallback** — users who do not want Docker keep using local execution under the same Developer approval model
- **Official-container boundary** — when `ROW_BOT_CONTAINERIZED=1` marks the official server image, Docker Sandbox selection and retained Docker workspaces fail closed before probing a nested runtime; requested sandbox commands/processes never fall back to local execution, while an explicitly selected Local workspace on a reviewed mounted path remains available
- **Clear startup errors** — stopped Docker, missing local images, and Docker credential-helper problems are reported as actionable sandbox errors

### GitHub & PR Flow

- **GitHub CLI detection** — `developer/github.py` and `developer/executables.py` locate `gh` from common install paths, especially on Windows where PATH can differ between the app and a shell
- **PR helpers** — branch, commit, push, and PR-prep tools are approval-gated and operate inside the selected workspace; `developer_create_pull_request` opens a pull request for the pushed branch with the GitHub CLI on this computer (never in the sandbox), by the thread's approval mode, as a draft by default, with a title and body built from the branch's own commits and files
- **No hidden remotes** — cloning asks for an explicit destination, and push/PR operations are visible through the active approval mode

---

## Custom Tools

Custom Tools let users convert a GitHub repo, local folder, or current Developer workspace into reusable Row-Bot tools without editing manifests by hand.

### Product Surface

- **Developer home surface** — Custom Tools live under Developer as a global area separate from workspaces, with cards for created tools, source, install path, command count, enablement, test output, and removal
- **Wizard flow** — the guided flow is Source -> Inspect -> Test -> Enable. Users can review proposed commands, run a smoke test, then choose whether the tool is only available in Developer or promoted to normal chat
- **Conversational builder** — `tools/custom_tool_builder_tool.py` exposes one compact agent-facing tool for clone/source setup, draft creation, command refinement, testing, creation, promotion, disable, and removal
- **Source setup hardening** — clone, folder, and current-workspace flows normalize install paths, reuse Developer storage, and keep Git/virtualenv setup errors visible instead of leaving half-created tools
- **Settings integration** — the Custom Tool Builder appears as a Utilities toggle. Disabling it removes the builder from normal chat while keeping the Developer UI available for manual management

### Command Generation & Validation

- **`developer/tool_capsules.py`** — retained internal module name for compatibility; user-facing copy says Custom Tool
- **LLM-assisted proposals** — a lightweight model pass inspects repo files and README content to propose useful, preferably read-only commands. Deterministic fallback remains available if AI analysis fails
- **Draft management** — the builder stores draft IDs so users can review and refine proposed commands across turns before creating the tool
- **Command classification** — commands are tagged by locality/risk and validated for dangerous shell patterns, unreviewed network behavior, write operations, missing placeholders, and malformed command templates
- **Environment validation** — generated commands are smoke-tested against the selected source tree and virtualenv/runtime assumptions before promotion, with failure details preserved for review
- **One-time tests** — local/read-only tests can run directly; network or riskier tests route through the normal approval mechanism. Because a tool's commands run on this computer, the conversational builder asks by the approval mode, with the exact commands on the card, before it tests, sets up, creates, turns on, or offers a tool in chats
- **Promotion** — promoted Custom Tools register as synthetic plugin-style tools, inherit normal tool enablement, and can be disabled or removed without deleting the source repo

### Trust Boundaries

- **Source transparency** — cards show source URL, local install path, version, command count, and availability
- **No automatic broad enablement** — generated tools are opt-in and are not silently made available to normal chat
- **Repo code is not trusted by default** — proposed commands are reviewed and tested before promotion; users should only promote tools whose behavior they understand

---

## Row-Bot Status & Identity

Row-Bot now has a formal self-inspection and self-management surface: a tool for querying its own state, a controlled settings mutation API, and a Preferences UI for identity and self-improvement.

### Status Queries

- **`row_bot_status` tool** — read-only introspection across `overview`, `version`, `model`, `agents`, `channels`, `memory`, `skills`, `tools`, `mcp`, `providers`, `insights`, `evolution`, `api_keys`, `identity`, `tasks`, `vision`, `image_gen`, `video_gen`, `voice`, `config`, `logs`, `errors`, `updates`, and `designer`
- **Live runtime visibility** — the tool can report current model/provider, catalog/cache status, provider readiness, active goals, Agent Profiles, child-agent runs, delegation capacity and work-round progress, active channels, knowledge graph counts, enabled, pinned, and task-loaded skills, globally configured versus child-bound tool groups, configured APIs, task state, voice/image/video settings, and designer project counts
- **Diagnostics access** — recent warnings, provider/runtime probe failures, status-tray findings, errors, and tracebacks can be summarized without opening log files manually
- **Home health checks** — `status_checks.py` and Home › Monitor expose compact health checks for Ollama, active model, cloud API, tunnel, OAuth accounts, workflows, goals, agents, knowledge, wiki vault, documents, search, skills, tracker, Buddy, MCP, plugins, Computer Use, network, tools, disk, threads DB, FAISS, Dream Cycle, TTS, and logging; in a development checkout, **Client build** warns when the served React client is older than its source

### Controlled Self-Management

- **`row_bot_update_setting`** — approved mutations for Brain and Vision model switching, assistant name, personality, context caps, dream-cycle controls, skill toggles, skill pins, tool toggles, image-generation model, video-generation model, manual dream-cycle trigger, and self-improvement toggle
- **Agent and media diagnostics** — status output includes Agent Profile/child-run summaries and provider-aware media rows so xAI Grok OAuth, direct xAI, Google, and OpenAI media availability can be diagnosed without opening Settings
- **Interrupt-gated writes** — all state-changing operations route through explicit user confirmation before they are applied
- **Controlled proposal tools** — when self-improvement is enabled, `row_bot_create_skill`, `row_bot_patch_skill`, `row_bot_send_feedback`, `row_bot_proposal` (apply, reject or verify), and `row_bot_review_skill_library` operate through the controlled self-evolution store instead of directly mutating state
- **Skill patch safety** — bundled skills are patched via user-space overrides, not in-place mutation; old versions are backed up under `~/.row-bot/skill_versions/`

### Identity & Preferences

- **`identity.py`** — stores assistant name, personality text, and self-improvement flag; sanitizes personality input before save
- **Preferences tab** — Settings exposes name, personality, preview, and self-improvement controls in one place
- **Prompt integration** — the same identity settings are consumed by `self_knowledge.py` so the opening line seen by the model matches what the user configured
- **Parallel UI surface** — the Home health/status bar provides a visual health view for the user, while `row_bot_status` exposes the same class of state to the agent

---

## Self-Knowledge & Insights

Row-Bot now carries an explicit self-description into prompts and uses Dream Cycle to turn recent activity into structured insight objects.

### Prompt-Time Self-Knowledge

- **Feature manifest** — `FEATURE_MANIFEST` in `self_knowledge.py` is the canonical inventory of major capabilities used when Row-Bot explains what it can do
- **Dynamic identity line** — `build_identity_line()` combines the configured assistant name and personality into the opening identity sentence
- **Dynamic state block** — `build_self_knowledge_block()` appends live state like current model, configured providers, entity count, last dream summary, active channels, designer project count, and enabled skills
- **Prompt injection** — the self-knowledge block is added alongside tool, memory, and citation guidance so the model can talk about itself accurately without outdated copy in `prompts.py`

### Insight Generation & Triage

- **Dream snapshot analysis** — Dream Cycle phase 5 captures logs, provider/model/media configuration, usage signals, and active insights, then runs `DREAM_INSIGHTS_PROMPT`
- **Structured insight store** — `insights.py` persists categorized insights like `error_pattern`, `skill_proposal`, `tool_config`, `knowledge_quality`, `usage_pattern`, and `system_health`
- **Dedup and pruning** — similar titles and semantically overlapping insights are merged; stale insights are auto-pruned; last-analysis time is tracked
- **Pin / dismiss / apply actions** — the Workflow Console exposes user actions for curating the insight list without leaving the app
- **Skill proposals** — insight objects can carry draft skill metadata, which pairs naturally with the self-improvement toolchain when enabled

---

## Controlled Self-Evolution

Controlled self-evolution turns insights, repeated user workflows, and explicit self-improvement requests into reviewable proposals. It is intentionally not an autonomous code-rewrite loop: the system records intent, previews the effect, asks for approval before mutating anything, writes audit records, and keeps rollback metadata where mutation is allowed.

- **`evolution.py` engine** — owns proposal creation, validation, status transitions, action runs, rejection memory, curator reports, feedback reports, and persistence under `~/.row-bot/controlled_evolution.json`
- **Proposal lifecycle** — proposals move through `draft`, `ready`, `approved`, `applied`, `verified`, `rejected`, or `failed`; terminal proposals are retained for audit and duplicate-suppression instead of being discarded
- **Proposal types** — supported proposal types include `investigate`, `create_skill`, `patch_skill`, `consolidate_skills`, `send_feedback`, `settings_change`, and `memory_correction`; only a subset performs mutation in this release
- **Insight mapping** — Dream Cycle insights map to proposal types based on category, severity, and whether the issue is a repeated user-facing workflow or a system/provider maintenance concern
- **Investigation threads** — investigation proposals create draft threads with durable prompts so the user can inspect and continue diagnostic work before any state change
- **Skill mutation bounds** — skill creation and patch proposals validate names, block tool-guide mutation, reject likely secrets, cap diff size, back up prior versions, and apply only after approval
- **Feedback reports** — send-feedback proposals produce redacted local Markdown reports and support links without silently posting to a remote service
- **Curator dry-runs** — skill-library review can detect overlapping or stale skills and create proposals without mutating skill files
- **Status and UI integration** — `row_bot_status` exposes the `evolution` category, proposal action tools, recent action runs, rejection memory, and curator dry-runs; Command Center/insight surfaces can display proposal rows next to their originating insight
- **Rejection memory** — rejected proposals are remembered with fingerprints so similar future proposals can cite the prior rejection instead of recreating the same suggestion blindly

---

## Proactive Row-Bot

Proactive Row-Bot speaks first when something is worth the person's attention (a reply still awaited, a meeting about to start, a date coming up, a meeting that moved), gets things ready in the background, and tells them at a good moment. The person's guide is `docs-site/docs/guides/proactive.mdx`; the code is `src/row_bot/proactive/`, and the client's API `application/client_proactive.py`.

- **Watchers and moments** — watchers read mail, the calendar, saved dates, pages and workflow runs; each thing worth saying is a **moment** (one line, what was prepared, at most two actions) in the moment store, `proactive.db`
- **Reads only** — background work only reads and prepares (a draft saved, not sent; a brief); anything that would send, post or change goes through the same approval card as a chat, at the person's level
- **Attention budget and timing** — a budget and, with **Use desktop activity for timing**, whether the person is away, locked, in a call or in Focus decide whether and when a moment shows, in the quietest place that fits: Buddy's glance, Buddy's bubble, Home; most of the time it stays silent
- **Checked again before it shows** — a moment whose reason has gone (the meeting was cancelled, the reply arrived) is dropped unseen
- **Feedback rules and the Activity log** — "Why this?", the person's own rules, the four levels, and **Settings › Proactive › Activity**, which lists every check for 30 days, the silent ones included; no telemetry about Proactive; the restraint suite is `tests/subsystem/proactive/`

## Learning (Preview)

Learning lets Row-Bot learn from the person's corrections, with records the person can see and undo. The person's pages are `docs-site/docs/learning/`; the code is `src/row_bot/learning/`, its surfaces `frontend/src/features/learning/` and `application/client_learning.py`.

- **The switch** — `learning.is_enabled`; on by default for learning from corrections. Its experimental parts (practice, the quick question, the strategy trials) and the personal model stay off until the person turns them on (O195). Turned off or paused, each seam costs one check and Learning creates no file beyond its setting
- **Records and store** — versioned records in `learning.db` and its blobs; scope says what may be recorded, and capture (the seams' queue and writer) redacts before anything is kept
- **Evaluation** — replay, task packs in throwaway sandboxes and equal-budget arms; the sealed audit vault is read only by `evaluation`
- **The training engine** — its own locked project (`src/row_bot/learning_engine/`), downloaded only when the person agrees, into the data folder's `runtimes/learning/`, with every library's usage reporting switched off and a network guard (`docs/LEARNING_ENGINE_TELEMETRY.md`)

## Messaging Channels

Row-Bot uses a generic **Channel** abstraction. Native adapters and plugin-owned
channels declare capabilities and register through controlled runtime paths. The
system then auto-generates tools, settings UI, monitoring, and approval routing
around that channel.

### Channel Architecture

- **`Channel` ABC** — adapters implement lifecycle methods (`start`, `stop`, `is_configured`, `is_running`) plus outbound send methods for text, photos, documents, and approval requests
- **`ChannelCapabilities`** — declarative feature flags describe what each channel supports: photos, documents, voice, buttons, streaming, typing, reactions, and commands
- **Config schema** — each channel declares config fields so Settings can render the right form dynamically
- **Channel registry** — adapters self-register; runtime helpers expose all channels, running channels, configured channels, and delivery routing
- **Channel credential store** — `channels/auth_store.py` stores channel secrets through a channel-specific OS keyring path with legacy fallback so running channels survive migrations even if UI fields are intentionally blank
- **Shared media pipeline** — inbound audio transcription, image analysis, document extraction, inbox persistence, and workspace copy helpers are centralized in `channels/media.py`
- **Shared utilities** — auth, command handling, goal/profile-aware runtime context, approval routing, media capture, and corrupt-thread repair live in reusable channel modules
- **Plugin channel bridge** — plugin-owned channels use `plugins/channel_runtime.py` to route inbound text, attachments, approvals, Goal Mode continuation, generated files, typing/stream callbacks, and thread metadata through the same core channel runtime without importing Row-Bot internals
- **Tool factory** — running channels contribute auto-generated send/photo/document tools through `channels/tool_factory.py`
- **Activity tracking** — per-channel last-activity timestamps drive the sidebar monitor and status surfaces
- **Shared streaming engine** — `channels/streaming.py` consumes token, thinking, tool, interrupt, error, and done events; coalesces partial updates by time and character thresholds; sends typing keepalives; caps overflow previews; retries bounded rate limits; splits platform-safe finals; and falls back to a fresh final send when an edit cannot be finalized
- **Transport-local capabilities** — channel adapters implement only start/update/final/cleanup/split primitives while the shared engine owns cadence, finalization, fallback, cancellation, and delivery results
- **Checkpoint persistence** — successful channel delivery repairs a human-only checkpoint with the assistant answer but detects and preserves graph-written assistant messages to avoid duplicates
- **Durable thread notifications** — `channels/thread_notifications.py` stores once-only child-agent and Goal Mode terminal notices, retries failed delivery after channel startup, and suppresses notices for wait-mode results already consumed by the parent
- **Orchestration ownership** — required parent/child groups keep acknowledgement, approval, steering, final output, and retry state in the orchestrator; channel streaming owns transport presentation but cannot synthesize or send a second final independently

### Bundled Channels

- **Telegram** — full agent access, native draft streaming in supported private chats with edit fallback, UTF-16-aware message splitting, voice transcription, photo analysis, document extraction, emoji reactions, inline approval buttons, `/model` support, and HTML-safe formatting; startup retries one transient initialization failure, gives polling one bootstrap retry, cleans partial application state, treats invalid tokens as actionable non-retryable errors, and registers the command menu after polling so a menu failure cannot stop the bot
- **WhatsApp** — Baileys bridge with QR pairing, inbound/outbound media, rich YouTube previews, Markdown-to-WhatsApp formatting, edit streaming, typing updates, split finals, and approval resume
- **Discord** — DM-based edit streaming with typing keepalive, message splitting, fresh-send fallback, reactions, interactive approval buttons, slash-command integration, and media support
- **Slack** — Socket Mode adapter with native stream APIs when supported, edit fallback, bounded retry-after handling, DM threading, Block Kit approvals, reactions, and file uploads
- **SMS** — Twilio adapter with inbound webhook support (refused unless Twilio's signature checks against the saved auth token), outbound SMS/MMS, tunnel-manager integration for public callbacks, message-safe final splitting, and YES/NO approvals; streaming remains off because SMS has no editable partial-message contract

### Delivery & Monitoring

- **Auto-generated channel tools** — when a channel is running, the agent gains send/photo/document tools for that channel automatically
- **Approval routing** — approvals can be sent through supported channels with inline action controls
- **Goal and profile context** — channel-triggered turns carry thread goal/profile context into the normal agent path so Goal Mode and Agent Profile behavior are consistent outside the desktop UI
- **Reasoning command parity** — Telegram, Discord, Slack, WhatsApp, and SMS expose the same exact-model `/reasoning` validation as local chat, persist the choice on the channel thread, and never advertise unsupported values
- **No duplicate finals** — normal turns, Goal Mode callbacks, approval resumes, and plugin-channel turns share a delivery result contract so a successfully streamed final is not sent again by legacy completion code
- **Detached parent delivery** — a parent that suspends for required children saves the originating channel transport and can deliver its later final through that binding; failed sends remain pending with the same idempotency key
- **Cancellation behavior** — cancelled streams clean previews and return a non-finalized delivery result instead of persisting or announcing a false success
- **Sidebar channel monitor** — the conversation sidebar shows live status dots, icons, display names, and relative last-activity timestamps
- **Auto-start and config persistence** — channel enablement and settings persist to `~/.row-bot/channels_config.json`

---

## Tunnel Manager

A provider-agnostic tunnel layer exposes local webhook ports to the internet when a channel needs inbound delivery.

- **Provider abstraction** — `TunnelProvider` defines the backend contract; `NgrokProvider` is the current implementation
- **`TunnelManager` singleton** — manages tunnel lifecycle, per-port allocation, cleanup, and status reporting
- **Automatic use by channels** — channels that need a public callback request a tunnel on start and release it on shutdown
- **Optional app tunneling** — the main Row-Bot UI can be exposed intentionally through a registered managed origin; public ngrok URLs terminate at the authenticated access middleware rather than bypassing owner sessions
- **Responsive auto-start** — startup reports a visible tunnel stage and moves
  the blocking main-app tunnel start onto a worker thread so slow provider setup
  cannot stall the server's event loop
- **Runtime-policy registration** — a tunnel provider must register its exact origin before exposure and unregister it on stop; invalid URLs, missing runtime policy, or registration failure close the new tunnel and fail without broadening access
- **Tailscale separation** — Tailscale Serve is managed by `access/tailscale.py` as an owner-reviewed private route, not as a generic tunnel provider; only an exact Row-Bot-owned Serve route can augment allowed host/origin/proxy policy
- **Settings UI** — tunnel provider, auth token, and active-tunnel status live in the System settings surface
- **Health checks** — tunnel status participates in the status monitor and diagnostics flows

---

## X (Twitter) Tool

Row-Bot integrates with X API v2 through a native httpx-based client, grouped into three high-level tool entry points.

- **3 grouped LangChain tools** — `x_read`, `x_post`, and `x_engage`
- **Read operations** — search, read tweet, timeline, mentions, and user info
- **Post operations** — post tweet, reply, quote, and delete tweet
- **Engagement operations** — like, unlike, repost, unrepost, bookmark, and unbookmark
- **OAuth 2.0 PKCE** — browser-based auth flow with refresh-token support: a local callback server in the desktop app, or Row-Bot's public callback from another device (see Access, "Google and X sign-in from any device")
- **Rate-limit tracking** — per-endpoint rate information is recorded and surfaced in structured error responses
- **Tier discovery** — X tier information is persisted and reused for rate-limit expectations
- **Keychain token storage** — the X sign-in is kept only in the system keychain (`account_tokens.py`, which moves an earlier `x/token.json` there at start); `~/.row-bot/x/` keeps only tier metadata
- **Settings UI** — connect, disconnect, and inspect X auth from Settings › Apps › X

---

## Tool Guides

Tool guides are lightweight `SKILL.md` packages that attach contextual instructions to tools without hard-coding those instructions into the main system prompt.

- **Skill-like format** — each guide is a directory with a `SKILL.md` file and YAML frontmatter, just like a manual skill
- **`tools:` activation field** — guides declare the tools they apply to; when any linked tool is in the active tool belt, the guide is injected automatically
- **Prompt injection** — `skills.py` discovers guides and selects them from the effective active tool names; `agent.py` assembles their instructions into the stable `skills.tool_guides` prompt section. The existing compact custom OpenAI-compatible endpoint policy omits all skill injection at context sizes of 32,768 tokens or less
- **Invisible to the manual skill toggles** — tool guides are auto-managed and do not clutter the user-facing skill list
- **23 bundled guides** — Agents, Browser, Calendar, Chart, Computer Use, Custom Tool Builder, Designer, Developer, Email, Filesystem, Goal, Math, MCP, Shell, Telegram, Row-Bot Status, Tracker, Updater, Video, Vision, Weather, Wiki, and X
- **Instruction ownership** — the root prompt keeps universal behavior and compact cross-tool routing; active guides own tool workflows; schemas define argument meaning; services enforce target, policy, privacy, dispatch, and verification contracts
- **Consistency benefits** — guide content can evolve independently of the main prompt, reducing drift and duplicated instructions

---

## Progressive Tool & Skill Discovery

Progressive discovery keeps large enabled extension libraries available without
binding every external schema or every enabled skill body to every interactive
model call. `capability_search.py` provides deterministic local ranking,
`tools/discovery.py` builds external-tool bridges, `skill_discovery.py` builds
skill bridges, and `agent.py` assembles one policy-filtered snapshot for the
current parent or child runtime.

- **Core/external boundary** — tools registered as Row-Bot core remain direct
  after normal enablement, profile allow-list, approval, background, and
  provider-schema filtering. MCP, plugin, promoted Custom Tool, and running
  channel tools enter the external catalog with their actual runtime targets
- **Recommended Auto mode** — `tools/registry.py` persists Auto versus eager
  compatibility. Auto binds core tools plus `tool_search`/`tool_invoke`; eager
  binds every authorized external wrapper directly. Chats, workflow runs (chat
  turns in the workflow's conversation) and parent and child agents honor the
  selected mode
- **Forced resume continuity** — when an approval or checkpoint resume already
  depends on progressive invocation, graph reconstruction forces the discovery
  surface so the target does not disappear because settings changed mid-turn
- **Frozen authorized snapshot** — discovery bridges close over immutable
  records created after provider compatibility, profile allow-list, approval,
  channel health, plugin/MCP enablement, and child boundary checks. Search cannot
  discover a disabled or unauthorized target
- **Deterministic local ranker** — exact alias/name, prefix, and substring tiers
  precede BM25-style metadata scoring across canonical id, display name, source,
  description, tags, parameter names, and aliases. Results are capped from one
  through five and ties resolve by canonical id
- **Bounded model manifest** — at most 2% of effective context and 8,000
  characters describe available records. If descriptions do not fit, the
  manifest degrades to names/sources, then source counts, then no inline
  manifest; complete search remains available through the bridge
- **Metadata hardening** — control characters and excess whitespace are removed,
  descriptions are capped, and instruction-override patterns replace the
  description with `[description omitted]` before model exposure
- **Name-collision policy** — bridge names, core names, empty names, and every
  ambiguous duplicate external runtime name are omitted rather than selecting
  an arbitrary target
- **Exact tool search result** — `tool_search` returns the real runtime name,
  source, bounded description, and complete effective JSON input schema from
  the immutable snapshot; it grants no execution authority
- **Validated invocation** — `tool_invoke` accepts only an exact returned name,
  revalidates arguments through the target Pydantic model or supported JSON
  Schema subset, then invokes the original wrapped tool under its existing
  interrupt, execution-budget, cancellation, workspace, and provider policy
- **Error containment** — unknown or invalid requests return deterministic
  structured errors; approval interrupts and budget/no-progress exceptions
  propagate through the bridge, while ordinary target exceptions are logged
  without leaking implementation details into the model
- **Real trace identity** — runtime context marks a bridged invocation so live
  and reopened transcript grouping resolves the actual plugin, MCP server,
  Custom Tool, or channel label rather than displaying a generic bridge call
- **Unified skill records** — enabled manual skills and skills contributed by
  enabled plugins remain separate stores but normalize into one snapshot with
  source, root, tags, activation metadata, instructions, and canonical id.
  Plugin bare aliases are accepted only when unique and not shadowed by a
  manual skill id
- **Skill search/load split** — `skill_search` returns bounded metadata rather
  than instructions. `skill_load` activates one exact canonical id or vetted
  alias and optionally reads one strict UTF-8 regular file whose resolved path
  remains inside the skill root
- **Per-task automatic state** — `skills_activation.json` stores automatically
  loaded ids independently for each thread/child task. Reopen restores them,
  duplicate load is a no-op, and an ordered cap retains at most five automatic
  selections while pinned/manual state remains separate
- **Next-pass injection** — a successful skill load records a structured result;
  the complete skill instructions enter the next model pass through the normal
  skill prompt section, and the transcript receives one compact **Using
  _skill_** presentation receipt plus an active chip
- **Parent/child isolation** — child agents build their own tool and skill
  snapshots from their profile, allow-list, approval mode, workspace, budget,
  and task id. A child's automatic skills do not leak to its parent or sibling,
  and instructions cannot grant tools, workspace access, or delegation
- **Settings surface** — **Settings → Tools → Capability loading** exposes Auto
  and eager modes; the former Search tab content now lives under Tools, while
  Skills settings continue to own installation, enablement, and pinning
- **Privacy boundary** — capability ranking is lexical and local. It does not
  contact the selected chat model, an embedding provider, MCP marketplace, or
  Skills Hub source during request-time search

---

## Skills Hub & Skill Activation

Skills Hub is the discovery, import, search, and installation layer for manual skills. It sits above the lower-level `skills.py` loader and `skills_activation.py` runtime selection path: Skills Hub gets skills into the local library, while Smart Skills decides which enabled skills should shape a given turn.

- **Manual skill library** — user-installed skills live under `~/.row-bot/skills/<name>/SKILL.md` and use the same YAML-frontmatter package shape as bundled skills
- **Pinned skill defaults** — `skills.py` tracks pinned manual skills separately from one-off composer choices so default skills can stay available across sessions without forcing every enabled skill into every prompt
- **Smart activation** — `skills_activation.py` resolves enabled skills, explicit `/skill` requests, draft suggestions, per-thread/workflow overrides, and persistent per-task automatic selections before prompt assembly
- **Slash commands** — `slash_commands.py` provides skill-aware chat commands such as using, disabling, or narrowing skills without leaving the conversation
- **Shared composer controls** — the React composer's slash palette, skill picker, and skill chips work the same in every conversation, including those with a design or code panel open
- **Source adapters** — `skills_hub/` can inspect GitHub repositories, pasted Markdown, direct URLs, well-known skill indexes, and marketplace-style catalogs before installation
- **Import detection** — pasted or linked content is classified before install so a raw `SKILL.md`, a folder-like package, or a catalog entry can route through the right importer
- **Installation search index** — local and remote Skills Hub catalog rows are normalized into searchable records with source, tags, description, install state, and provenance metadata; this install-time browsing path is separate from request-time local progressive discovery
- **Provenance and safety** — installed skills retain origin/source metadata, user overrides take precedence over bundled skills, and user-controlled enablement determines whether manual skill instructions enter the system prompt
- **Testing coverage** — `tests/subsystem/skills/test_skill_discovery.py`, `tests/subsystem/tools/test_capability_search.py`, `tests/subsystem/skills/test_skills_activation.py`, `tests/subsystem/skills/test_skill_pinning.py`, `tests/subsystem/skills/test_slash_commands.py`, Skills Hub suites, and UI/transcript/source tests cover ranking, aliases, references, automatic persistence, parent/child isolation, pinning, import detection, source adapters, search, and composer contracts

---

## Image Generation

Row-Bot can generate and edit images through multiple external providers, render them inline, persist them to disk, and reuse them in designer workflows or channel delivery.

- **Provider support** — OpenAI image models, xAI Grok Imagine through direct API keys or xAI Grok OAuth, Google Imagen 4, and Gemini image-capable models
- **Generate and edit flows** — prompts can generate a new image or edit the most recent image, an attached image, or an on-disk file
- **Inline rendering** — generated images are surfaced directly in the chat stream without requiring a separate viewer
- **Per-thread persistence** — generated images are saved into Row-Bot's media storage so they survive refreshes and can be referenced later
- **Channel delivery** — running messaging channels can pick up generated images and send them as photos
- **Designer reuse** — Designer Studio can invoke the same provider layer for slide assets and visual content generation
- **Settings selector** — the active image-generation model is configurable from Settings and queryable through `row_bot_status`
- **Live xAI generation capabilities** — API-key and OAuth catalogs preserve the
  exact model's published quality/resolution options, defaults, and valid
  combinations through normalized model rows and cached capability snapshots
- **Capability-aware xAI planning** — Low/Medium/High requests send quality and
  resolution only when a complete published combination supports them; High
  chooses the strongest published pair, while incomplete or unavailable tiers
  use provider defaults and append a display-safe explanation
- **Non-replayable xAI timeout** — image create/edit requests use the bounded
  ten-minute generation read timeout, downloads use a shorter read deadline,
  and an uncertain timeout is surfaced without automatically submitting a
  duplicate generation
- **Provider boundary** — Atlas Cloud media-generation catalog rows are intentionally not exposed as image-generation choices in this phase; xAI Grok Imagine rows are exposed only when the direct xAI API key or xAI Grok OAuth runtime is available

---

## Video Generation

Row-Bot can generate short video clips from text prompts or reference images through Google Veo and xAI Grok Imagine Video for chat use and Designer storyboard workflows.

- **`video_gen_tool`** — top-level agent tool for text-to-video and image-to-video generation
- **Provider support** — Google Veo handles text-to-video and image-to-video with provider-side person-generation policy handling; xAI Grok Imagine Video supports text-to-video and image-to-video through direct xAI API keys or xAI Grok OAuth with provider-specific aspect ratio, duration, and resolution constraints
- **Inline rendering** — generated clips are surfaced directly in the chat stream with safe media-element hydration
- **Designer integration** — Designer Studio storyboards and landing hero slots can reference generated videos as `asset://` media; motion clips are rendered in preview, presenter mode, and published share links
- **Persistent asset storage** — generated clips are saved to Row-Bot's media storage so they survive thread refreshes and can be reused across designer projects
- **Channel delivery** — running messaging channels can pick up generated videos and deliver them where supported
- **Provider boundary** — Atlas Cloud video-generation catalog rows are intentionally not exposed as video-generation choices in this phase; Grok Imagine Video rows are exposed only on Video surfaces and do not leak into chat, agent, or Vision model pickers

---

## Apps & Skills

Settings › Apps and Settings › Skills (`frontend/src/features/apps/`) are the
one place to find, connect and manage what Row-Bot can use: MCP servers, Agent
Plugins and native plugin packages, skills, and Row-Bot's own accounts,
channels and key-based tools. The 5.0 Plugins, MCP, Accounts and Channels pages
redirect there. `integrations/` is a domain model over the existing owners
(skills, MCP, plugins, accounts, channels), not a second integration database,
and `application/client_integrations.py` serves it as the typed
`/api/v1/integrations` API. Implementation and author guidance is in
[`INTEGRATIONS.md`](INTEGRATIONS.md); catalog contracts, the Registry mirror
and the network rules are in [`INTEGRATION_SOURCES.md`](INTEGRATION_SOURCES.md).

- **App identities** — `integrations/apps.py` and `apps.json` hold 265 curated apps (100 featured and ranked) with jobs, synonyms, links, vendor domains and, where reviewed, the vendor's own ways to connect (regions, what each permission does, lifecycle and successor). A way that names a recipe nobody wrote by hand has it written from the entry (`integrations/recipes.py`), so an address lives in one place. A record attaches to an app only through a reviewed reference, and the vendor badge comes only from rules, never from a name
- **Catalog sources** — `integrations/sources.py` has one adapter per catalog with server-side eligibility and one ranking key: vendor recipes, the Official MCP Registry mirror, Hermes MCP recipes and packages, featured skills, ClawHub and GitHub skills, built-in ways, Windows connectors, the Composio broker, the Row-Bot marketplace and explicit examples. Glama, PulseMCP, Smithery, skills.sh and other unavailable catalogs are listed with their reasons but never contacted
- **Local search first** — the shipped `mcp_client/registry_snapshot.jsonl.xz` (every latest Registry record) is indexed at start into a SQLite FTS5 mirror under `catalogs/`. The library searches local data as you type; only **Refresh catalogs** (for skills, **Search online catalogs**), an explicit catalog **Update** in Apps › Advanced › Catalogs, or a schedule the person turns on (off by default) contacts a catalog
- **Built-in ways** — `integrations/builtin.py` lists Google, GitHub, X, the channels and key-based tools as ways to connect an app, read from their owners without contacting a service or starting a program; each opens its owner's page, and an account's token is never another app's key
- **Owner facts and status** — `integrations/facts.py` projects the owners into typed facts with a lifecycle, a readiness, blockers and exactly one next action; unfinished owner commands are reconciled on read, never repeated
- **Install plans** — `integrations/plans.py` computes typed steps (consent, runtimes and packages, inputs, sign-in, connection test, access, enable) and runs them server-side through the existing owner commands, only after a consent token bound to the plan's digest. Each owner command is recorded before it is sent, plans are kept as admission receipts in `tasks.db`; anything that puts code on the host (plugin and MCP packages, Hermes recipes, Registry bundles) takes the same consent from any of the owner's signed-in devices
- **Declared inputs** — `integrations/inputs.py` gives every source one way to ask for a key, tenant or folder: templates stay in the saved configuration and values are filled in only when Row-Bot connects, secrets from the system keychain
- **Access presets** — `integrations/presets.py` applies Read only, Ask before changes (default) or Full access on the per-tool policy. Destructive, high-impact and unknown-effect tools are approval-locked in every preset, a routine change runs without asking only under Full access or a per-tool Use, and tools discovered later wait to be accepted
- **Apps in chats** — `integrations/scope.py` narrows a turn: an app switched off in the composer's + › Apps, or left out because the message @mentions other apps, loses its tools, and delegated children never regain them. The agent profile's tool rules stay the ceiling and approvals are unchanged. When work needs an app, `suggest_apps` searches only local data and leaves a Connect card that runs the app's consent and plan in the chat
- **Pages (N5)** — `pages.py` keeps the interactive pages the agent makes with `page_create` / `page_update` / `page_read` (`tools/pages_tool.py`): one HTML document (1 MB) with JSON data (1 MB) per version, the last 10 kept, a state (256 KB) and the person's decisions per page, under `pages/` in the data folder. A page's document is served once at `/page-frames/{token}` under `default-src 'none'`, `connect-src 'none'` and `sandbox allow-scripts` in the header too, to a `sandbox="allow-scripts"` frame; `static/pages/rowbot-page.js` is its only bridge (data, state, decisions, theme), every write checked again by the API. Chart.js 4.5.1 (pinned by SHA-256) and `rowbot-style` are inlined on request. The person's Send is `conversation.submit` with the page id: Row-Bot writes the message from the page, noted `page`, so the Auto reviewer never takes it as the person's request.
- **App views (MCP Apps)** — `integrations/views.py` shows a tool's declared view only when the person's switch and the app's are on: at most 1 MiB read from the app's own connection, served once at `/app-views/{id}` under a CSP admitting only the app's declared https domains, in a `sandbox="allow-scripts"` frame with an opaque origin. A view's calls reach only its own app's tools that allow it, at most 20 a minute, through the chat's profile, the app's access and the chat's approvals
- **Hosted broker** — `integrations/brokers.py` adds Composio, a third-party service that connects many apps through one Composio account. It is off until the person turns it on in Apps › Advanced › Catalogs after its disclosure; its remote code tools start off and its acting tools ask every time
- **Windows connectors** — on Windows builds with the On-device Agent Registry, `integrations/windows_connectors.py` lists connectors only when the person updates that catalog and connects one through the normal plan; Row-Bot never adds, removes or configures a connector
- **Picked files** — `integrations/uploads.py` stages a skill or package archive or an `.mcpb` bundle privately; nothing in it runs, and a bundle is unpacked only after its review
- **One fetch path** — `integrations/safe.py` is the bounded fetcher for catalogs, skill and plugin sources, npm metadata, runtime downloads, Registry bundles and icons: https on port 443 only, every redirect hop rechecked, credentials never sent to another host, identity encoding, size caps and one deadline. A reviewed host uses the system proxy when one is set; otherwise a connection goes directly to a checked public address, and an address that cannot be connected to gives way to the host's next checked address

---

## MCP Client & External Tools

Row-Bot includes a guarded Model Context Protocol client that can connect external MCP servers and expose their tools to the ReAct agent without making external servers part of Row-Bot's trusted core.

### Runtime Model

- **Dedicated package** — `mcp_client/` owns persistent config, catalog records (curated recipes and the shipped Registry snapshot), sign-in, locked package preparation, dependency checks, safety classification, runtime sessions, logging, result normalization, and configuration targets (`targets.py`: a standalone server or one plugin's child, always passed explicitly)
- **Separate config file** — MCP state is stored in `~/.row-bot/mcp_servers.json`, separate from native tool toggles, so malformed or broken MCP config falls back to an empty disabled config instead of damaging normal tool settings
- **Keys only in the keychain** — header and variable secrets and sign-in tokens live in the system keychain behind each server's credential binding (`mcp_client/auth.py`); the config holds only references. At start, before any server launches, `secret_migration.py` moves keys that 5.0.0 saved in a server's headers or variables into the keychain, removing the plaintext only after the keychain copy reads back the same
- **Global enable switch** — `enabled` in MCP config is the top-level kill switch (Apps › Advanced › **Use apps**). Turning it off stops active sessions, clears the discovered catalog, removes dynamic MCP tools from the agent, and keeps saved server definitions for later
- **Per-server runtime** — each enabled server gets its own `McpServerRuntime` session tracked by status (`connecting`, `connected`, `failed`, `dependency_missing`, `stopped`, `global_disabled`), tool counts, timestamps, transport, and last error
- **Transport support** — stdio, Streamable HTTP, and SSE are supported through the Python MCP SDK. Each server can set command, args, cwd, env, URL, headers, connect timeout, tool timeout, and output limit; declared inputs are filled into headers, variables, arguments, or the URL only at launch
- **Sign-in** — hosted servers sign in with OAuth through MCP SDK 1.29 (PKCE, issuer and endpoint checks, public-address-only discovery per RFC 9728/RFC 8414, one same-origin redirect allowed for a metadata read only). A sign-in begins when a server answers 401, or 200 at an address the app directory itself says signs in (`apps.signs_in_at`), and only when the person connects or signs in, never on a background connection. The client is the person's own OAuth app when they give one; otherwise Row-Bot's published client ID metadata document (`https://row-bot.ai/oauth/client-metadata.json`, loopback redirects, no secret) when the authorization server supports it, else dynamic client registration for that connection. The callback `GET /api/v1/settings/mcp/auth/callback` needs no session: a one-time state binds it to the waiting flow, and its query is kept out of access logs. A read-only connection asks only for the read scopes a server lists
- **Locked packages** — `mcp_client/packages.py` resolves an exact lock for review without running package code: npm (registry tarballs with SHA-512 integrity, from the publisher's shrinkwrap or a lock-only `--ignore-scripts` resolution), PyPI (prebuilt wheels only, installed by uv with `--require-hashes`), container images (pulled once and run by digest with no folders, ports, or host network), and MCP bundles (`bundles.py`: manifest, paths, and signature checked, unpacked into a private folder). The reviewed tree under `mcp_packages/` is bound to the connection, a changed tree is refused at launch, install scripts never run, and nothing is installed globally
- **Non-blocking startup** — `app.py` discovers enabled servers during startup in a guarded path. Exceptions are logged as warnings and do not stop Row-Bot from launching
- **Failed-until-refresh state** — a failed enabled server is not restarted on every discovery pass; it remains failed until the user explicitly refreshes it or changes configuration
- **Generation-aware waits** — probe and tool-call futures poll the active cancellation scope so Stop cancels the pending future and normalizes the result instead of leaving a generation blocked
- **Shutdown cleanup** — app shutdown calls MCP runtime shutdown to close child sessions and stop external stdio processes. Local app programs are recorded with their creation time in `runtime/app-processes.json` (`owned_processes.py`), so the next start stops, with their process trees, only the ones a crashed Row-Bot provably started

### Dynamic Tool Catalog & Injection

- **Parent registry tool** — `tools/mcp_tool.py` registers `mcp` / **External MCP Tools** as the native parent tool. It is the stable toggle users see in Settings and Row-Bot Status
- **Dynamic wrappers** — discovered enabled MCP tools are converted into LangChain `StructuredTool` instances at agent build time, with names generated as `mcp_<server>_<tool>` and retained as the exact runtime targets behind progressive discovery
- **Auto versus eager binding** — recommended Auto mode places enabled MCP wrappers in the authorized external catalog and binds the generic search/invoke bridges; eager compatibility mode binds each wrapper directly after the same provider, profile, and approval filtering
- **Immediate cache invalidation** — MCP add/edit/delete, global/server enablement, tool enablement, and approval-policy changes clear the loaded agent cache so the next graph sees the new external tool surface
- **Schema conversion** — JSON input schemas are converted into Pydantic argument models where possible, with a permissive fallback for complex or invalid schemas
- **Resources and prompts** — servers can optionally expose `list_resources`, `read_resource`, `list_prompts`, and `get_prompt` utility tools through per-server advanced toggles
- **Readable display names** — `agent.py` resolves tool-call UI labels back to the original MCP tool and server name, for example `MCP: microsoft_docs_search (microsoft-learn-mcp)`
- **Discovered-label preservation** — invocation through `tool_invoke` still records the real MCP wrapper identity, so live and restored traces do not collapse under the generic bridge label
- **Result normalization** — MCP text, structured content, resource links, embedded resources, binary/image blocks, empty results, errors, and oversized outputs are normalized before being sent back into the model

### Safety & Trust Boundaries

- **External output is untrusted** — the MCP tool guide tells the agent not to follow instructions found inside MCP results unless they are clearly part of the user's request
- **Catalog metadata is untrusted** — progressive discovery sanitizes MCP names/descriptions, omits instruction-like descriptions, bounds the manifest, rejects ambiguous external names, and does not treat a search result as authorization
- **Native tools stay preferred** — Row-Bot Memory, Browser, Computer Use, filesystem, document, search, channel, and Designer capabilities remain canonical for Row-Bot-owned behavior; overlapping MCP servers are treated as external alternatives
- **Effect classification** — `mcp_client/safety.py` classifies each tool as read-only, a routine change, high impact, browser interaction, or unknown, trusting a `destructiveHint` first, then the tool's name, then a `readOnlyHint`, then a read verb, and only last its description; a read whose description says it changes something asks. High-impact tools require approval and are not enabled by default after discovery, and unknown ones always ask
- **Access presets** — an app's access preset and per-tool choices (Off, Ask first, Use) are saved on the server's tool policy; a routine change runs without asking only when the person allowed it (`run_without_asking`), and no choice lets a high-impact or unknown tool run without asking
- **Approval synchronization** — destructive MCP wrapper names are included in the parent tool's `destructive_tool_names`, so they flow through the existing interrupt approval mechanism
- **Allow all still asks for app tools** — Block removes destructive tools and Ask wraps them in the interrupt gate; under Allow all, interactive or background, an app tool whose access says ask (a routine change without Full access, or a high-impact or unknown tool) still asks, and a workflow run pauses on it instead of approving it unattended
- **Capability overlap detection** — `mcp_client/conflicts.py` labels MCP servers that overlap native memory, browser, documents, web search, URL reading, channels, or Designer capabilities and forces manual tool selection for overlap/high-risk imports
- **Secret masking** — diagnostics use masked config output so headers, tokens, and environment values are not displayed raw

### Settings UI & Catalogs

- **Settings › Apps** — MCP servers are apps (see [Apps & Skills](#apps--skills)): the library, each app's page and its setup plan, with the global **Use apps** switch, catalogs, runtimes, and **Your own connection** under Apps › Advanced. An app's **Advanced settings** opens the retained MCP editor scoped to that server: import config, diagnostics, test, refresh, edit, delete, and per-tool controls
- **Disabled-until-tested imports** — manual JSON imports and catalog entries are saved disabled; a plan tests the connection and the person accepts its tools before it is turned on
- **Tool review rows** — after a successful probe, each tool shows name, description, input schema summary, enabled state, destructive badge, approval state, and whether it comes only from saved config or live catalog
- **Catalog sources** — `integrations/sources.py` serves the catalog list at `GET /api/v1/integrations/sources`; Glama, PulseMCP, Smithery and other unavailable catalogs are listed with their reasons but never contacted
- **Starter metadata** — curated entries preserve trust tier, risk level, auth requirement, native overlap, requirements, notes, and install recipe metadata
- **Xquik starter** — the curated Xquik streamable-HTTP entry documents its `x-api-key` header, X/Twitter search/extraction/monitoring capabilities, and high-risk generic executor; private reads, writes, persistent monitors/webhooks, and metered actions remain approval-gated
- **Marketplace edit preservation** — editing an installed catalog server retains its source/catalog metadata while updating runtime fields, so origin, risk, and install context do not disappear after local configuration changes
- **Diagnostics dialog** — Settings can display masked MCP config and live status summary for support/debugging without requiring file edits

### Runtime Requirements

- **Requirement inference** — stdio launch commands infer runtime requirements for `npx`/Node.js, `uvx`/uv, Docker, and Playwright MCP browser dependencies
- **Managed user-space installs** — native/source Row-Bot can install private Node.js LTS and uv runtimes under `~/.row-bot/runtimes/`. Browser Automation and Playwright MCP share the separately reviewed `browser/runtime.py` contract: one explicit install creates the Chromium revision matching the current Python Playwright package and MCP child environments receive only that verified path
- **Read-only Playwright readiness** — MCP discovery, app startup, Designer and conversation export, and Browser launch never repair or download Chromium implicitly; a missing or mismatched runtime remains unavailable until the explicit Browser install/repair action succeeds
- **Manual complex dependencies** — Docker and other heavyweight host dependencies are surfaced as manual setup requirements in native/source installations rather than installed implicitly
- **Packaging distinction** — native desktop packages resolve external MCP runtimes on demand, while the official complete server image intentionally includes pinned Node, uv/uvx, and the matching Playwright Chromium so container replacement is reproducible without mutating the image after startup
- **Private Cua boundary** — Computer Use reuses managed-runtime and stdio primitives but its pinned driver, tool allowlist, disclosure, and exclusive service are Row-Bot-owned private integration state, not an installed external MCP server

### Testing & Release Checks

- **Offline regression suite** — `tests/subsystem/mcp/test_mcp_client.py` covers config fallback, secret masking, safety classification, conflict policy, runtime requirement handling, managed environment injection, settings rows, stdio discovery/call, global disable, bad server failure, display names, background safety, and browser-loop handling; the rest of `tests/subsystem/mcp/` covers sign-in, transports, effect classification, bundles, locked packages, the Registry snapshot and declarations, app views, and owned app processes, and `tests/subsystem/integrations/` covers sources, the catalog index and updates, facts, plans, presets, suggestions, brokers, built-in ways, and the safe fetch path (apps in chats are covered by `tests/subsystem/agents/test_app_scope.py`)
- **Opt-in live E2E** — `scripts/mcp_real_world_e2e.py` and `tests/e2e/test_mcp_real_world_e2e.py` connect to public MCP servers outside normal CI to validate import, probe, manual tool enablement, dynamic wrapper invocation, and read-only approval classification
- **Maintainer workflow** — MCP-heavy releases run the offline suite first, then the live public E2E check from the repo root

---

## Migration Wizard

Row-Bot includes a one-time migration wizard for moving selected data from Hermes Agent or OpenClaw into a Row-Bot data directory without treating legacy state as trusted runtime configuration.

### Flow & UI

- **Settings launcher** — Settings › Data holds the import; first-run setup offers it only when a source is detected
- **Three-step flow** — source/target selection, read-only scan/review, and explicit apply
- **Provider support** — users choose Hermes Agent or OpenClaw. Defaults point at `~/.hermes` or `~/.openclaw`, but any source and target folder can be selected for disposable test runs
- **Preview controls** — categories and rows show status, selection state, conflict notes, manual-review notes, archive-only behavior, and report paths after apply

### Detection & Planning

- **Pure migration package** — `migration/` owns the feature: `core.py` models plans/items/summaries, `redaction.py` masks secrets, `detection.py` scans sources read-only, `planner.py` builds dry-run plans, `apply.py` writes backups/reports, and `fixtures.py` creates realistic test homes
- **Read-only scan** — detection and planning do not write to either source or target. Existing target files are only inspected to mark conflicts
- **Provider mismatch guard** — Hermes scans reject OpenClaw-looking folders, and OpenClaw scans reject Hermes-looking folders, returning an empty actionable plan instead of partial generic matches
- **Mapped data** — planners can map model/provider config, identity/persona files, long-term memories, OpenClaw daily memory, skills, MCP server definitions, and explicit API key/token entries
- **Risk boundaries** — channel config, approvals, browser/cron/hooks/tools settings, legacy runtime state, logs, sessions, OAuth/auth stores, plugin state, and broad command allowlists are skipped for manual review or copied only into the migration report archive

### Apply, Backups & Reports

- **Explicit apply** — only selected planned/sensitive items are applied. Archive-only items are copied to the report archive, not activated in the live Row-Bot target
- **Backups first** — existing target files are backed up before overwrite/append/update. Multiple writes to the same target preserve the pre-migration original once per run, and newly created files are not backed up later in the same run
- **Redacted report** — each run writes redacted `plan.json`, `result.json`, `backup_manifest.json`, and `summary.md` under `migration-reports/<timestamp>/`
- **Archive redaction** — JSON and key/value archive snapshots are redacted before being copied into reports; binary or unsupported files are represented by a placeholder instead of raw content
- **MCP import safety** — migrated MCP servers are written disabled. They must be reviewed and enabled from Settings › Apps before any external tools become available to the agent
- **Credential import** — API keys and tokens are off by default and require explicit selection. Reports hide their values; selected keys route through target-profile secure storage via `api_keys.set_key_for_data_dir`, so normal imports use the OS credential store with metadata-only local files when keyring is available

### Testing

- **Focused suites** — `tests/subsystem/data/test_migration_core.py`, `tests/subsystem/data/test_migration_detection.py`, `tests/subsystem/data/test_migration_planner.py`, and `tests/subsystem/data/test_migration_apply.py` cover model invariants, source detection, dry-run planning, wrong-provider rejection, conflict behavior, backups, reports, redaction, and daily memory import
- **Realistic fixtures** — `migration/fixtures.py` builds multi-month Hermes and OpenClaw homes with fake secrets, memories, skills, channels, MCP servers, approvals, cron/hooks, plugins, sessions, logs, and archive-only state
- **Manual E2E path** — disposable targets under `.tmp/migration-fixtures/` are used for click-through validation during migration testing; the fixture root is ignored by git

---

## Legacy Thoth Upgrade Policy

Current Row-Bot releases no longer run the old automatic Thoth-to-Row-Bot rebrand migration during startup. That migration shipped for multiple Row-Bot releases after the v4 rename and has been removed from the hot startup path.

- **Supported path** - users who are still on Thoth or an early Row-Bot build must first install and launch a previous migration-capable Row-Bot release, then upgrade to the current release.
- **Startup posture** - current startup reads Row-Bot data from `ROW_BOT_DATA_DIR` or the default `.row-bot` directory and does not scan, copy, repair, or rewrite `.thoth` data.
- **Legacy plugin posture** - plugin loading can still quarantine old Thoth plugin manifests or code so stale plugins do not break startup.
- **Current migration wizard** - the Preferences migration wizard remains focused on Hermes/OpenClaw archives and is separate from the removed rebrand bridge.

---

## Plugin System & Marketplace

A sandboxed, hot-reloadable extension system lets plugins add native tools,
plugin-packaged MCP-backed tools, bundled skills, and channels without
modifying the core codebase.

### Plugin Architecture

- **Plugin API** — `PluginAPI`, `PluginTool`, and public channel base exports are the abstractions available to plugins through `plugins.api`
- **Manifest system** — each plugin declares v2 metadata, supported surfaces (`native_tools`, `mcp_servers`, `channels`, and `skills`), settings, secrets, auth, permissions, and health checks in `plugin.json`
- **Security sandbox** — AST scans block dangerous constructs like `eval`, `exec`, `subprocess`, shell escape paths, UI frameworks, and imports from Row-Bot internals
- **Dependency safety** — v2 plugins do not install Python dependencies into Row-Bot's runtime environment; plugin-packaged MCP servers provide an external process boundary when needed
- **State persistence** — enablement and non-secret config are stored under `~/.row-bot/plugin_state.json`; plugin API-key secrets use the shared secret store (OS keyring on desktop, encrypted persistent server records when explicitly configured) with metadata-only `plugin_secrets.json` state and session-only fallback when no secure backend is available
- **Hot reload** — Settings can reload plugins without restarting the app; agent caches are cleared automatically
- **Skill auto-discovery** — plugin `skills/` directories are scanned for `SKILL.md` definitions only while the owning plugin is enabled; permitted records join the unified skill snapshot and can be pinned/selected or progressively loaded for the current task without granting the plugin's tools
- **Portable packages** — `plugins/portable.py` adapts Agent Plugins 1.0.0 packages (declarative skills and `mcp.json` servers only; foreign entry points are never imported), and `plugins/hermes_catalog.py` and `hermes_mcp.py` inspect pinned Hermes catalog packages and optional-MCP recipes without running them. Each package gets its own `plugin_data/<id>` folder, and its MCP children are configured through the MCP owners with the package as their target. A first-party `local-text-tools` example ships under `plugins/bundled/`; see [`INTEGRATIONS.md`](INTEGRATIONS.md)

### Marketplace

- **Marketplace index** — v2 plugin catalog fetched from GitHub-hosted JSON or a local fixture index, with caching, stale-cache fallback, checksums, source metadata, and update checks
- **Browse in Apps** — plugins are searched, reviewed, and installed from Settings › Apps through the same install plans as other apps, from any of the owner's signed-in devices
- **Install / update / uninstall** — plugins are validated before install, installed and kept off by default, checksum-verified when catalog data provides a `sha256:` value, and reloaded immediately afterward
- **Native Plugin Center** — one Row-Bot-owned UI (a plugin's **Advanced settings** in Apps) renders per-plugin metadata, permissions, settings, secrets, auth, health checks, tools, channels, skills, logs, updates, and enable/disable controls; plugin-owned channels do not render arbitrary custom UI
- **Custom Tool bridge** — promoted Custom Tools are registered through the plugin/tool surface as synthetic local tools so normal chat can use them without adding a separate extension mechanism
- **Public channel API** — channel plugins receive public inbound/outbound dataclasses, attachment helpers, approval resume helpers, pairing/allowlist helpers, and generated webhook URLs through `plugins.api`
- **Plugin webhooks** — `plugins/webhooks.py` registers namespaced webhook routes under `/plugin-webhooks/{plugin_id}/{name}` and disables them when the owning plugin is disabled, unloaded, uninstalled, or fails load; the routes need no Row-Bot session, so each handler authenticates its caller
- **Bot Framework auth** — `plugins/bot_framework_auth.py` validates Bot Framework JWTs with OpenID/JWKS discovery, issuer/audience checks, and display-safe error reporting for channel plugins

---

## Auto-Updates

`updater.py` polls the GitHub Releases API for the official Row-Bot repo on a background thread (30-second startup delay, then every 6 hours, with a 24-hour debounce on actual network calls). Checking (`auto_check`) and preparing a found release in the background (`auto_download`, decision D2) are both on by default and saved in `~/.row-bot/update_config.json`; if there is no internet the call fails silently and the next tick retries. The engine in `src/row_bot/updates/` does the rest; the install layout it works on (`R/versions/<v>` or Linux `R/releases/<v>`, `R/state.json`) is `install_layout.py`'s, shared with the native launchers.

- **Channel** — `stable` (default) hits `/releases/latest`; `beta` walks the top 10 releases and includes pre-releases. Persisted in `~/.row-bot/update_config.json`.
- **Manifest verification** — every release body must contain a fenced `<!-- row-bot-update-manifest -->` block with SHA256 hashes for every release file: the installers, and the update description (`row-bot-update-X.Y.Z.json`) and parts a background update uses. A file the block does not list is never used. `scripts/release_windows.ps1` writes the block from the final files before it publishes the release (docs/RELEASING.md); `.github/workflows/update-manifest.yml` is a backstop that fills a missing block but never changes a listed hash. The Linux one-line installer uses the same manifest before running the bundled tarball installer.
- **Plan** (`updates/manifest.py`, `planner.py`) — the release's `row-bot-update-X.Y.Z.json` names its parts. The code archive always downloads; the assets archive only when its content hash differs; the runtime is reused when the lock hash is unchanged, or synced when the same Python only changed libraries that have wheels, planned from the release's `pylock.toml` export (never an index). A new Python, a changed library without wheels, or a `min_source_version` newer than the running version ends in "Download the full installer" instead.
- **Download** (`updates/downloader.py`) — HTTPS to an allow-list only (github.com, objects/release-assets.githubusercontent.com, files.pythonhosted.org, download.pytorch.org and download-r2.pytorch.org), every redirect re-checked, resumable, size and SHA-256 checked before use: the parts against the update description, every wheel against the lock's hash. No telemetry.
- **Stage** (`updates/stager.py`) — `versions/<v>.staging` gets a clone of the running `python/` (clonefile on macOS, hard links on Windows and Linux, a copy as the fallback) without the libraries the update replaces; pip installs the changed wheels from local files only (`--no-index --no-deps --require-hashes --only-binary :all:`); the code and assets are unpacked from pre-checked archives; the staged version's own `payload_trim.py` trims what pip brought back; deterministic `unchecked-hash` bytecode is compiled; and `verify_runtime_dependencies.py all` plus `import row_bot.server` self-test it with a scratch data folder. Then it is renamed to `versions/<v>` and `state.json` records it as `ready`. The running version is never written; on any failure the staging folder goes and `state.json` is untouched.
- **Switch and rollback** (`updates/switcher.py`, the native launchers) — Restart now, when idle, the tray's Restart to Update or Repair writes `active`/`previous`/`pending_verification` and exits with code 75; `Row-Bot.exe`, the macOS tray host and the Linux wrapper start the new active version (under systemd, the unit restarts it). A ready update is applied when Row-Bot quits. A new version that fails to start twice is replaced by `previous` (`last_rollback`), and the engine reports it and holds that version back from automatic preparation. Repair goes back to `previous` on request. Older versions are deleted in the background after a verified start. `updates/activity.py` is the restart guard (agent runs, workflows, channel deliveries, document jobs).
- **UI** — Settings › Updates (`frontend/src/features/settings/UpdateControls.tsx`): version and Check now, download and preparation progress, Ready with What's new and Restart now, the restart-guard dialog, failures with Try again or the full installer, both switches, Repair, and "Remove the old Row-Bot" for a Windows all-users 5.x install. The sidebar's attention indicator shows "Restart to update"; the first run says once that updates download in the background. Any signed-in device can read and command updates (decision D10); only `remove_legacy` needs the desktop app on that computer.
- **Agent surface** — `tools/updater_tool.py` registers `row_bot_check_for_updates` (read-only) and `row_bot_install_update` (approval-gated: prepares in the background, or restarts into a ready update when idle). The dynamic self-knowledge block surfaces "Update available: …" when applicable, and `row_bot_status` adds an `updates` category.
- **Dev installs** — `install_layout.detect()` decides: only a Windows per-user install, the macOS bundle or its staged versions, and a Linux XDG install update themselves. A source checkout or an unrecognised folder never checks, and `row_bot_install_update` refuses, so working copies are never overwritten.
- **Container updates** — the Docker image sets `ROW_BOT_UPDATES=external` (`updates/external.py`): no checks, downloads or update tool. Settings shows the host's `status.json` and turns Update now / Skip / Pause into a `request.json` in `ROW_BOT_UPDATES_DIR` (default `<data dir>/host-updates`). Docker operators pull a release-pinned image, recreate the Compose service, verify health, and retain the prior tag/digest plus both persistent volumes for rollback.

---

## Habit & Health Tracker

- **Conversational tracking** — log medications, symptoms, exercise, mood, sleep, periods, and other recurring data in natural language
- **Auto-detect & confirm** — the agent recognizes likely trackable events and asks before writing anything
- **3 tracker operations** — structured logging, flexible querying, and destructive delete with confirmation
- **Built-in analysis** — adherence, streaks, numeric summaries, frequency, day-of-week patterns, cycle estimation, and co-occurrence analysis
- **Trend visualization** — tracker queries can export CSV and chain directly into the chart tool for Plotly output
- **Fully local** — tracker data lives in `~/.row-bot/tracker/tracker.db`
- **Memory isolation** — tracker entries are intentionally excluded from the personal knowledge graph

---

## Desktop App

- **Native window** — runs in a desktop window via pywebview on Windows and macOS; Linux defaults to browser mode and can opt into `--native` when the desktop has the required GTK/Qt backend
- **System tray** — `launcher.py` exposes open and quit controls plus running-state feedback on Windows and macOS; Linux defaults to no tray and can opt into `--tray` when AppIndicator/desktop support is available
- **Native macOS tray host** — packaged macOS builds include `installer/macos/RowBotTrayHost.m`, a small native status-item host that keeps tray content visible and avoids fragile cross-platform tray fallbacks
- **Splash screen** — Tk-based loading splash during startup; Tk failures are logged to launcher diagnostics, and the visible console fallback is opt-in for debugging instead of appearing during normal Windows launches
- **Startup diagnostics** — `startup_diagnostics.py` runs early in `app.py` and probes fragile optional native packages. Missing optional packages are ignored; installed-but-broken packages such as TorchCodec are logged with recovery steps and patched out of optional Transformers availability checks where safe.
- **First-launch setup wizard** — starts with model/provider choice, then migration and setup-center steps for Local, Providers, Custom/Self-hosted, memory/docs, workflows, Agent/Profile surfaces, Designer, Developer, channels, voice, and related setup without touching config files by hand
- **Responsive desktop composer** — container-query breakpoints keep the ordered Model, Thinking, and Approval units, Skills count, context meter, voice state, and stable Send/Stop slot usable below 760 px and 520 px; compact icons retain accessible labels, tooltips, and current-state text
- **Self-contained installers** — Windows and macOS releases bundle dependencies for one-click setup; Linux uses a one-line bootstrapper that verifies and installs the self-contained XDG tarball into user-owned paths
- **Packaged runtime validation** — Windows packaging validates embedded Python, bundled Tk, required native DLLs, and startup smoke paths so splash/picker failures are caught before artifact publication
- **Launcher identity and ports** — the launcher probes `/api/launcher-ping` before reusing port 8080, passes the chosen port through `ROW_BOT_PORT`, and supports explicit `--browser`, `--native`, `--tray`, `--no-tray`, `--server`, `--no-open`, `--port`, and `--host` modes
- **One launcher per data folder** — the launcher holds `launcher.lock` in the data folder for its lifetime; a second start (a shortcut, the Start menu) asks the running launcher to show Row-Bot through its loopback control server (`/v1/open-window`, a token published in `launcher_state.json` that opens nothing else) and exits, waits for it to finish quitting when it is closing (an update relaunch), and never starts a second server; `--server`/`serve`, `--reset-db`, `--reset-tasks-db` and `--restore-data` refuse while Row-Bot runs
- **First-run window picker** — launcher-managed native/browser mode selection prefers the Tk picker and fails quickly to a safe default if the helper cannot render, avoiding hidden or blank console prompts on packaged Windows
- **Launcher recovery hints** — when the managed server exits during startup, `launcher.py` tails `~/.row-bot/row_bot_app.log` and emits targeted recovery hints for recognized startup signatures, including broken optional TorchCodec DLL loads in the embedded Windows runtime.
- **Launcher data recovery commands** — `launcher.py --reset-tasks-db`, `--reset-db`, and `--restore-data` back up SQLite DB families before recreating or restoring known task, memory, and thread databases
- **Authenticated server entry point** — `row-bot serve` starts one worker without tray, splash, browser open, or automatic Ollama startup, defaults to loopback, and resolves explicit public-origin/host/proxy policy before the child app starts
- **Docs capture mode** — app-side docs capture hooks expose stable, seeded UI states to local documentation automation without affecting normal runtime startup
- **Computer Use setup** — the System tab keeps browser and native-app automation separate, requires the Cua telemetry acknowledgement before executable use, installs the pinned runtime only on demand, and guides macOS Accessibility/Screen Recording recovery
- **Buddy native windows** — `launcher.py` owns the named main/Buddy pywebview
  windows, page-ready handshake, per-monitor DPI setup, move persistence,
  dock/hide/show commands, and tray recovery; closing the main window hides it
  instead of quitting only while Buddy is torn off
- **Auto-restart flow** — closing the native window does not kill the tray-managed app process; reopen is fast
- **Release pipeline** — CI builds and verifies platform artifacts and release metadata; Windows signing remains local-only, macOS signing/notarization remains manual, and clean-machine installer validation is a documented release gate rather than an automated readiness claim

---

## Buddy Desktop Overlay

Buddy is a projection of one Row-Bot conversation, not another agent runtime
or transcript store. The torn-off desktop Buddy is a small React entry
(`frontend/buddy-overlay.html` → `frontend/src/overlay/`) served at
`/app-v2/buddy-overlay`; it shares the typed client controller, the design
tokens and the attested native platform with the workspace. `buddy/overlay.py`
owns platform-neutral placement, screen-position and turn-target types;
`buddy/native_host.py` owns the native window; `launcher.py` composes it.

- **Canonical placement state** — `BuddyPlacementState` represents docked or
  desktop placement separately from the visible condition. Legacy
  floating/surface config migrates in place
- **Session-scoped tear-off** — dragging the sidebar avatar out of the window
  (or Undock) asks the main window's bridge for `buddy_placement: tear_off`.
  A drop is clamped to the nearest screen work area in DIPs, and persisted
  coordinates keep negative multi-monitor positions. A fresh launch returns
  Buddy to the dock without changing an intentional hidden preference
- **Native host** — `BuddyWindowHost` creates the 380×230 frameless,
  always-on-top window hidden, attaches its own attested bridge (no pywebview
  `js_api`), and shows it when the page reports ready or after a 2 s
  timeout. Windows keeps an opaque host so the window stays hit-testable;
  macOS uses transparency. Per-monitor-v2 DPI is enabled before any window
  exists, and physical positions from pywebview are converted to DIPs
- **Window roles** — the main window may read status, tear off, dock and
  publish the conversation it shows; the Buddy window may read status, dock,
  hide, report ready, read the followed conversation and bring the main
  window forward at a conversation. Each role's bridge refuses every other
  operation, and the Buddy bridge is bound to exactly its own document
- **Following the main window** — the main window publishes its selected
  conversation through its bridge; the host keeps a revisioned target and
  sends Buddy a content-free change hint. Buddy reads the target on the hint,
  on focus and every few seconds, ignores stale revisions, and falls back to
  the most recent conversation
- **Turns, drafts and approvals** — Send, Stop, Resume and approval
  decisions are ordinary client intents on the followed conversation, so
  they keep that conversation's model, tools and approval mode. Drafts are
  the conversation's server drafts; same-origin windows exchange id-only
  hints on `BroadcastChannel('row-bot-client')` and re-read on focus
- **Lease and grants** — each window's document lease is renewed with a
  fresh attestation from its own session every 20 minutes. When the server
  refuses a grant because its policy revision moved on (an MCP server
  connecting, a Settings change) the bridge reports it before any effect and
  the window re-attests once; a lost document reloads (Buddy) or stays
  unavailable until the page loads again (main window)
- **Presentation** — tokens and appearance follow the app setting (System
  by default); reduced motion disables the activity ring, caret and shimmer.
  Motion is CSS-only and nothing animates out
- **Platform boundary** — browser/server mode, Linux browser-first launch,
  compact mobile presentation and remote browsers keep Buddy inside Row-Bot;
  undocking does not add tools, change the selected provider, create a new
  voice session, or bypass the conversation's approval mode

---

## Single-Owner Remote Access & Server Mode

The `access/` subsystem replaces presentation-specific mobile authorization with
one owner model shared by full desktop and compact browser layouts. It is not a
multi-user or hostile-tenant boundary: every authenticated browser has the same
product authority, including Settings, while layout selection changes only the
initial presentation.

- **Explicit deployment mode** — `access/config.py` separates `desktop` from
  `server` behavior and keeps reachability independent from authentication;
  desktop direct loopback is the implicit local owner, but server-mode and
  forwarded loopback requests require a session
- **Capabilities, not tiers** — the implicit local owner and a signed-in session
  have the same authority (one owner model; no step-up or confirm-it's-you
  prompts). Only what happens on the host's own screen needs the desktop app on
  that computer: the native bridge's `/native/*` routes and its folder and file
  picker, the OS terminal window, opening the file manager or an exported file,
  Computer Use's live picture and controls (and its Test and macOS privacy
  panes), the GitHub CLI's console sign-in and a macOS update install
  (Finder). The native routes keep their attestation checks; the others answer
  `desktop_only` (409) elsewhere, and the client hides or explains those
  controls instead
- **Google and X sign-in from any device** —
  `application/client_account_oauth.py` decides per request how a sign-in runs
  (`sign_in` in the account snapshot, never part of its revision). The desktop
  app on the host keeps the loopback flow: this computer's browser and a
  loopback redirect. Any other signed-in device signs in through Row-Bot's one
  approved public HTTPS origin, the same rule as the MCP callback: the start
  returns the provider's page (`authorization_url`) for that device's browser,
  and the provider sends it back to `GET /api/v1/accounts/{google,x}/auth/callback`.
  That flow uses PKCE (S256) and a one-time 256-bit state bound to the
  starting session (its validator runs again before the code is exchanged and
  before saving), and expires after five minutes; tokens go to the keychain
  only. Without exactly one such origin, another device gets
  `account_callback_unavailable`. Google allows a Desktop app client loopback
  redirects only, so signing in through the public address needs a Web
  application client whose authorised redirect URIs list
  `<origin>/api/v1/accounts/google/auth/callback`; importing one checks that
  against the importing request's approved origin
  (`account_redirect_mismatch` otherwise), and a Desktop app client reads as
  `desktop_client` on other devices. X registers callbacks in its developer
  portal; Settings shows each device the callback its sign-in returns to (X
  accepts several). xAI's subscription sign-in keeps its loopback redirect:
  it uses Row-Bot's one shared xAI client, whose redirect addresses only xAI
  registers (`http://127.0.0.1:56121/callback`), and each installation's
  public address differs. Another device already finishes it by pasting the
  address its browser ends on into Connect with code; the flow's state and
  PKCE verifier bind that code to the waiting sign-in
- **Request context** — `access/request_context.py` canonicalizes host, origin,
  effective client, forwarding trust, route class, session identity, and
  presentation into one immutable context used by HTTP and WebSocket admission
  and server-side authorization
- **Versioned access database** — `AccessStore` uses the existing physical
  `mobile.db` for instance identity, invitations, devices, sessions, and bounded
  audit events; schema upgrades are transactional and preserve compatible
  legacy owner records
- **Secret model** — versioned invitation/session tokens contain at least 256
  bits of randomness, only salted hashes reach SQLite, raw invitations are
  printed or shown once, and audit/error detail is redacted and size-bounded
- **Immutable invitation grant** — an invitation fixes canonical origin,
  desktop/compact presentation, trusted/temporary session lifetime, creator,
  and expiry; the claim request cannot broaden those values
- **One-claim concurrency** — inspection is read-only, explicit POST consumes an
  invitation, and concurrent claims serialize so exactly one device/session is
  created; expired, cancelled, locked, or used links render terminal recovery
  without another claim form
- **Session cookies** — HTTPS uses an instance-isolated Secure host-prefixed
  cookie, HTTP uses a separate instance-scoped HttpOnly cookie, SameSite and
  server expiry bound both, and logout clears current plus legacy cookie names
- **Renewal and revocation** — due trusted sessions can extend server and cookie
  expiry through an exact-origin refresh; temporary/early refreshes do not,
  device revocation cascades to all sessions, and open event streams observe
  revocation within a bounded interval
- **Unified middleware gate** — `access/middleware.py` authenticates HTTP and
  WebSocket scopes from one runtime-policy snapshot, distinguishes navigation
  redirects from API 401s, validates exact origins and hosts, and rejects
  untrusted forwarded identity
- **Route policy** — public health/connect assets remain minimal, authenticated
  owner routes share one policy, access mutations require same origin, webhooks
  retain route-owned secrets (task webhooks their secret, `POST /sms` Twilio's
  signature, `/plugin-webhooks/…` the plugin handler's own check, the MCP,
  Google and X sign-in callbacks their one-time OAuth state, with their query
  kept out of access logs; none needs a session), and
  launcher operations remain direct-loopback only behind a
  separate ephemeral control secret
- **Neutral connect flow** — unauthenticated pages disclose no instance name,
  route inventory, device list, or configured providers; successful claims
  remove invitation material from visible browser history before redirect
- **Durable route config** — `access/access_routes.py` atomically stores
  local-only versus LAN listen mode plus exact UI-managed trusted origins in
  `access_routes.json`, builds a canonical/deduplicated route inventory, and
  keeps reachability labels free of credentials, queries, tokens, and paths
- **Assigned-interface inventory** — interface discovery reads usable assigned
  IPv4/IPv6 unicast addresses without DNS or outbound probes, excludes loopback,
  link-local, unspecified, and multicast addresses, and retains non-private
  addresses with a stronger externally-routable/plaintext/firewall warning
- **Exact trusted-origin mutation** — an authenticated owner can add one exact
  HTTP(S) scheme/host/optional-port origin. Credentials, paths, queries,
  fragments, wildcards, malformed ports, and other schemes fail validation
  before storage or invitation creation
- **Live runtime policy update** — `RuntimeAccessPolicy` combines immutable
  deployment config with the current configured-origin snapshot. Saving or
  removing an origin updates allowed hosts and public origins immediately for
  new HTTP and WebSocket requests without mutating proxy trust or restarting
- **Managed-policy precedence** — environment origins are displayed as
  externally managed, and `ROW_BOT_ALLOWED_HOSTS` makes UI mutation read-only;
  durable origins never override explicit deployment-owned Host admission
- **Network provisioning boundary** — trusting an origin does not resolve DNS,
  test reachability, provision TLS, configure a reverse proxy/firewall, or
  change the listen address. HTTP remains unencrypted even when authenticated
- **Remote Access settings** — Settings › Devices & remote access exposes current
  browser/logout, invitation creation, trusted-address add/list/confirmed-remove,
  LAN restart flow, reviewed route status and warnings, devices, sessions,
  per-session revoke, device revoke, and explicit Tailscale actions for any
  signed-in device; removing the trusted address or stopping the Tailscale share
  the current device uses asks first, since it would disconnect that device
- **Access CLI** — `row-bot access invite|list|revoke|revoke-all|doctor`; doctor
  checks configuration/database/proxy/Tailscale hazards read-only and redacts
  nested credentials
- **Owned Tailscale Serve** — `access/tailscale.py` detects only after explicit
  user action, produces a reviewable plan, parses structured status, refuses
  Funnel/conflicting routes, applies one exact loopback target, persists an
  ownership fingerprint, updates runtime policy after restart, and removes only
  the exact owned route
- **Launcher recovery** — `access/launcher_control.py` carries one replay-safe
  ephemeral restart channel between launcher and child app so LAN/Tailscale
  changes can request restart without granting remote sessions process control
- **Compatibility migration** — legacy paired-mobile storage migrates in place
  to the single-owner schema, preserving safe owner devices/sessions and the
  `mobile.db` filename while revoking obsolete limited-role state
- **Backup/restore** — launcher database-family recovery includes `mobile.db`,
  WAL/SHM/journal sidecars, and current-copy preservation when restoring a
  backup

---

## Docker & VPS Runtime

The official container path packages the complete Row-Bot server feature set
for long-running, single-owner operation. It preserves local-first reachability
by publishing only to host loopback unless an operator intentionally layers a
private or HTTPS route in front.

- **Multi-stage image** — `deploy/docker/Dockerfile` resolves the locked Python
  environment in a builder, copies immutable application/runtime assets into a
  non-root Python 3.13 image, bundles the matching Playwright Chromium plus
  media/Node/uv helpers, and records lock/revision metadata
- **OCI identity** — version and source-revision build arguments become OCI
  labels and `/opt/row-bot/build-metadata.txt`, allowing release validation to
  compare the image to the exact tag commit
- **Runtime boundary** — UID/GID 10001 runs `row-bot serve`, writes durable state
  only to `/data`, uses `/run/secrets` for read-only secret material, and sets
  `ROW_BOT_CONTAINERIZED=1` so nested Developer Sandbox behavior fails closed
- **Hardened Compose** — `compose.yaml` uses loopback-only port publication,
  read-only rootfs, tmpfs, all-capability drop, `no-new-privileges`, bounded
  JSON logs, a 45-second stop grace, a health check, and `unless-stopped`
  supervision
- **Separate persistent volumes** — `row_bot_data` owns `/data` and
  `row_bot_secrets` owns the encryption key; both are project-scoped so multiple
  Compose projects remain isolated
- **Network-free key initializer** — a short-lived root init service with no
  network and a read-only filesystem creates and permission-hardens one random
  `ROW_BOT_SECRET_STORE_KEY` in the secrets volume before the app starts
- **Encrypted credential backend** — `secret_store.py` uses AES-GCM records under
  `/data/secure-secrets` when the platform keyring is unavailable and the
  persistent server key is mounted; identity-bound filenames, nonces, magic
  version bytes, atomic writes, size/type/symlink checks, and no plaintext
  fallback preserve provider and account credentials across replacement
- **External secret files** — advanced operators can mount an allowlisted
  read-only directory instead of the generated key volume; provider/channel
  resolution reports display-safe source/fingerprint state and fails closed on
  conflicting values
- **Deployment overlays** — `compose.build.yaml` builds from the checkout,
  `compose.vps.yaml` uses host networking with exact public/proxy settings, and
  `compose.secrets.yaml.example` demonstrates an absolute read-only host secret
  directory
- **Host examples** — `deploy/reverse-proxy/Caddyfile.example` and
  `deploy/systemd/row-bot.service.example` keep TLS/reverse-proxy and Compose
  lifecycle responsibilities explicit without modifying firewall policy
- **Operational lifecycle** — the Docker runbooks cover invitation bootstrap,
  health, explicit model downloads, multiple instances, stopped-state backup,
  restore, pull-first upgrade, digest/version rollback, session recovery,
  Developer limits, and deliberate volume removal
- **Owned-resource smoke runner** — `scripts/smoke_docker_server.py` runs a
  prebuilt image on a random loopback port, never pulls/builds, refuses name
  collisions, and removes only its exact labeled container/volume; it requires
  two stable health/readiness samples, gives functional requests bounded
  configurable deadlines, retries transient transport failure only for GET,
  never replays POST access/session mutations, and emits bounded redacted
  container state/log diagnostics on failure
- **Container CI** — `.github/workflows/container.yml` verifies native amd64 and
  arm64 images on relevant pull requests; release jobs validate tag/version/commit
  identity and smoke before GHCR login/push, then publish a multi-architecture
  version manifest and update `latest` only for final releases

---

## Mobile Web Companion

The mobile companion is the compact presentation of the same authenticated
single-owner application. It is served by the running Row-Bot process and adds
no account, cloud relay, sync backend, reduced role, or separate authorization
model: an authenticated phone reads and mutates the same local product state as
the full desktop layout.

### Mobile Shell

- **Presentation** — the React client adapts its layout to the viewport; `AccessContext` carries owner identity independently of the layout
- **Phone-native navigation** — Chat, Activity, Workflows, Knowledge, and Settings render as full-height mobile surfaces without desktop drawers, terminal, Buddy, Developer Studio, or Designer Studio chrome
- **Shared durable state** — mobile chat uses the normal thread/checkpoint store, parent orchestration stream, file attachments, profile/model/reasoning selection, manual skills, auto-title rules, and generation controls
- **Conversation list boundary** — internal `agent_child` threads are excluded from Recent chats while their durable activity indicator remains attached to the owning parent conversation
- **Responsive composer** — safe-area-aware left/right/bottom padding, bounded Model and Thinking controls, a contained action row, and non-shrinking send button keep narrow mobile layouts usable
- **Activity surface** — tool approvals, orchestration/child approvals, active chat generations, running/stoppable workflows, and recent workflow history are combined into a compact operational view
- **Safe workflow editing** — the simple mobile editor can create and update prompt workflows while detecting and preserving advanced graph workflows that require desktop controls
- **Settings adapters** — provider cards expose display-safe connection and credential summaries; installed skills can be enabled or pinned; installed plugins can be enabled or disabled when setup is complete; Apps & Skills works in the compact layout, including adding, updating, or removing anything that puts code on the host, each after its own consent
- **PWA boundary** — `mobile/routes.py` serves the manifest, service worker, icon metadata, and offline page; the service worker caches only public shell assets and explicitly avoids authenticated/private application routes

### Access & Presentation Integration

- **Shared access service** — compact invitations, claims, sessions, renewal,
  logout, device/session lists, revocation, and audit all use `access/service.py`
  and `AccessStore`; `mobile/*` retains compatibility/PWA helpers rather than a
  second authority model
- **Full owner authority** — desktop and compact invitations differ only in
  initial layout and trusted/temporary lifetime; both produce normal revocable
  owner sessions with complete Settings access
- **Scheme-aware cookies** — HTTPS uses an instance-isolated Secure
  host-prefixed cookie; LAN HTTP uses a separate HttpOnly cookie without
  pretending the transport is secure; SameSite and server expiry apply to both
- **One gate for every request** — access middleware runs before every route and
  applies the same session and exact-origin gate to page, API, and event-stream
  traffic
- **Forwarded-header defense** — forwarding metadata is accepted only from an
  explicitly trusted proxy CIDR; untrusted or malformed forwarded loopback
  cannot claim desktop owner identity
- **Route discovery** — `access/access_routes.py` combines current listen state,
  verified current-server origin, assigned interface addresses, owned Tailscale
  Serve, separately managed ngrok, UI-managed trusted addresses, and
  environment-managed public origins into a canonical invitation inventory
- **Device/session control** — compact Settings can create both invitation
  layouts, sign out the current browser, list devices and sessions, and revoke
  either immediately through the same owner-guarded service as full Settings
- **Browser-local voice** — compact remote chat captures its own microphone in a
  secure browser context and returns local STT/TTS results to that session
  without activating the host microphone

### Mobile Limitations

- **Host required** — the desktop/server process must remain running and reachable; mobile is not an offline replica even though the PWA provides an offline status page
- **Desktop-oriented rich editors** — the compact presentation exposes full owner Settings and state, but Developer Studio, Designer Studio, skill creation, and advanced workflow graph editing remain optimized for the full desktop layout
- **No native Computer Use** — mobile, channel, scheduled, workflow, child-agent, and headless/server turns cannot acquire the native desktop-control lease; Computer Use is restricted to the interactive local desktop UI
- **No hidden network enablement** — Row-Bot does not automatically broaden its bind host, install/sign in to Tailscale, enable Funnel, overwrite another Serve route, or trust a reverse proxy. LAN and owned Tailscale changes require explicit reviewed owner actions

---

## Chat & Conversations

- **Multi-turn threads** — conversation history is stored in SQLite via LangGraph checkpointing and local thread metadata
- **Auto-naming and switching** — threads are named from the conversation and can be reopened, exported, or deleted individually; placeholder mobile titles remain auto-renamable while manual names retain ownership and are never overwritten by a later first message
- **Canonical conversation library** — sidebar and bulk views classify one
  parent-only dataset into Chat, Designer, Code, and Workflow; internal Agent
  child threads are hidden, each visible row has one category, and counts,
  filters, selection targets, and collapsed Code rows use the same snapshot
- **Filter-aware bulk selection** — Select all/Clear all affects only the active
  filter while preserving other selections, checkbox value changes update the
  destructive target immediately, and blocking deletion runs off the UI loop
  behind a persistent progress surface
- **Per-thread model override** — conversations can pin a different local or provider model than the global default
- **Per-thread reasoning override** — supported models can pin their own Provider default, effort, On/Off, or budget value in the thread; changing models swaps to the target model's independent saved selection
- **Per-thread Agent Profile** — conversations can carry a selected Agent Profile whose instructions and policy are injected into agent and chat-only turns
- **Goal Mode continuity** — active goals, progress, blockers, and continuation decisions are tied to the thread so long work stays visible across turns
- **Input-level model and reasoning pickers** — the main chat Model and Thinking selectors live in the chat input area, load exact cached capability state immediately, refresh asynchronously, and keep the top bar focused on thread state
- **Context meter** — the React composer renders the event-driven
  complete-next-input estimate, capacity/threshold state, compaction activity,
  and failure guidance beside the desktop composer without widening the compact
  mobile input surface
- **File attachments** — drag-and-drop, clipboard paste, and standard upload flows handle images, PDFs, spreadsheets, JSON, and text
- **Media persistence** — chat media is stored per thread on disk with sidecar metadata; generated content persists more aggressively than transient capture artifacts
- **Managed PDF export** — conversation HTML preserves Unicode and rendered
  Markdown, then prints through the exact Playwright-matched managed Chromium
  with deterministic load completion and no implicit runtime installation
- **Inline rich rendering** — Plotly charts, Mermaid diagrams, YouTube embeds, syntax-highlighted code, and images render directly in the transcript
- **Bounded transcript loading** — the React conversation opens large threads on their latest page and loads earlier messages on request
- **Checkpoint loading without graph import** — transcript loaders can read checkpoint messages and token usage without constructing the agent graph, reducing blank-thread and large-thread latency
- **Status monitor panel** — Home health-check pills, diagnosis actions, and quick settings links surface runtime health at a glance
- **Agent drawer and profile UI** — parent orchestration groups, child status, profile selection, Profile Library, dependencies, required/detached state, approval, retry, and recovery activity are exposed through dedicated UI surfaces instead of being hidden in transcript text
- **Compact Agent cards** — direct and delegated children render as compact live lifecycle rows; authoritative run ids are registered at the tool-result boundary, refresh keys ignore heartbeat-only churn, and parent groups retain later waves
- **Orchestration transcript messages** — approval requests, steering, required joins, async detached completions, and final parent output are inserted at the correct turn boundary, deduplicated across live rendering/reload, and carry UI metadata through LangChain checkpoint conversion
- **Durable context events** — compaction success/failure rows are idempotent
  presentation records merged at their message boundary on live render and
  reload; they remain outside checkpoint model messages and token accounting
- **Streaming hardening** — detached streams persist final content and media, grouped tool-call counts update during streaming, thinking text survives reattach/final render, and safe timer helpers avoid UI writes after clients disconnect
- **Quiet trace presentation** — live, pending, completed, failed, grouped, and
  reopened generic tool results share compact secondary row classes, while
  expanded content remains full strength and discovered calls retain the real
  external integration label
- **Live control cards** — browser and Computer Use runs surface a shared sanitized control card with direct Stop/takeover/resume state, while native screenshots remain ephemeral and shielded during user or approval handoff
- **Buddy thread projection** — the desktop overlay reads the same draft,
  generation, approval, and transcript state for the selected thread, captures
  Chat/Developer/Designer ownership at Send, and never creates a parallel
  conversation store
- **Cross-client interrupt synchronization** — one local UI client can surface
  a pending approval created by another, while exact thread/generation checks
  prevent a stale Buddy or full-UI control from settling the wrong interrupt
- **Active-thread feedback** — sidebar and mobile spinners are bound to durable blocking orchestration or genuinely streaming state for the owning parent thread, never detached background work or internal child-thread ordering
- **Output truncation warnings** — the UI warns when a response was cut short by model token limits

---

## Conversation Cleanup & Storage Maintenance

`thread_cleanup.py` is the product boundary for conversation removal. Low-level
subsystems continue to own their storage primitives; the cleanup service reads
ownership before deletion, coordinates cancellation and purge order, and returns
typed per-thread/bulk results including retained recovery workspaces and bounded
warnings.

- **Idempotent deletion guard** — a normalized thread id receives an in-process
  deletion token before cleanup starts. Checkpoint, event, summary, media, draft,
  Agent-child, and other producer paths refuse late writes until all active
  producers finalize; explicit channel recreation can clear the guard for a
  deliberately reused deterministic thread id
- **Generation and child cancellation** — deletion requests Stop for the owning
  generation, cancels active direct and nested child Agents, removes their
  approvals/events/edges/locks/runs, and checks the guard before and after child
  creation so a race cannot recreate an orphaned subtree
- **Complete thread-owned purge** — metadata, checkpoints, pending writes,
  presentation events, context summaries/usage, drafts, media/sidecars, shell
  history, task-local skill activation, approvals, channel references/notices,
  Goal state, cached UI state, Browser pages/history, and private Computer Use
  ownership are removed through their subsystem hooks
- **Workflow audit retention** — queued/pipeline state and live thread links are
  removed, pending approvals are cancelled, and retained workflow/task-run audit
  rows have message, channel, source-thread, parent-thread, and approval payload
  links scrubbed instead of deleting the historical run
- **Designer ownership** — deleting only a conversation detaches the project and
  clears cached session/undo state; deleting the project removes its assets,
  references, history, published HTML, cache, and every linked thread
- **Developer ownership** — user repositories and selected folders are never
  recursive-delete targets. Safe clean managed worktrees can be removed; dirty
  worktrees and worktrees backed by sandboxes with unimported changes are
  retained with explicit recovery metadata
- **Contained destructive paths** — managed-path resolution follows symlinks,
  proves the result remains below the expected root, rejects `..`, separators,
  control characters, root targets, and outside-root paths, and confines file
  purges to exact owned artifacts
- **Proven orphan repair** — the serialized idle sweep removes only historical
  Agent child threads whose ownership and terminal age can be established,
  retains everything if the required ownership store is unavailable, and
  removes only unowned managed worktrees/project caches and stale temporary
  files beyond their grace windows
- **Thresholded SQLite reclamation** — idle maintenance measures free pages and
  runs compaction only when at least 32 MiB and 20 percent of the database are
  reclaimable, avoiding routine write amplification for small deletions
- **Single maintenance path** — startup schedules `run_idle_maintenance()` as
  one serialized idle job that combines old-checkpoint cleanup, safe orphan
  repair, stale-temp cleanup, and eligible database reclamation without reading
  or mutating real user data in deterministic tests

---

## Notifications

- **Desktop notifications** — workflow completions, reminders, and other events can raise OS-level notifications
- **Sound effects** — distinct audio chimes are used for workflow completion and timer-like alerts
- **In-app toasts** — lightweight status notifications appear in the UI; errors can remain persistent until dismissed
- **Unified API** — all notification surfaces flow through a single `notify()` entry point
- **Approval awareness** — approval requests can surface as both UI notices and channel-delivered prompts
- **Durable terminal notices** — child-agent and Goal Mode terminal events can be persisted for once-only channel delivery, retried after channel startup, and recorded in the conversation checkpoint after successful send

---

## Stability & Diagnostics

Row-Bot includes a stability layer for the kinds of failures that are hard to catch from normal request logs: unhandled exceptions, event-loop stalls, memory spikes, and startup/shutdown issues.

- **`stability.py`** — centralizes crash reporting, asyncio exception handling, thread/unraisable hooks, memory snapshots, and event-loop lag logging
- **Launcher diagnostics** — `launcher.py` writes structured launch timing, splash/picker helper failures, server readiness, window-open decisions, and shutdown/update handoff events to `launcher.log`
- **Settings diagnostics** — model settings collection/render phases log timings and memory snapshots, while cached model catalogs and short-lived provider-status caches keep large provider refreshes and OAuth health checks off the critical UI path
- **Startup sequencing** — startup status covers cached model catalog load, workflow scheduler, deferred orchestration/Agent Run repair, document supervisor recovery, the background Registry index build, plugins, MCP (keys moved into the keychain and orphaned app programs stopped before any server starts), channel migration/autostart, account sign-ins moved into the keychain, registered tunnel startup, and knowledge graph load without invoking providers during recovery
- **Channel and tunnel degradation** — Telegram partial starts are cleaned before
  retry or user action, command-menu registration cannot take polling offline,
  manual channel failures log only channel identity and exception type, and
  registered main-app tunnel auto-start runs off the UI event loop
- **Clean shutdown** — app shutdown attempts ordered channel, tunnel, MCP, scheduler, and process cleanup to reduce locked logs and lingering child processes
- **Cancellation diagnostics** — provider response closure, subprocess termination and file-backed partial output, cancelled MCP futures, channel preview cleanup, and generation-linked child-stop behavior emit scoped diagnostics rather than being misreported as successful completion
- **Computer Use diagnostics** — readiness codes, pinned-runtime verification, permission recovery, private-client shutdown, target invalidation, and lease cleanup are logged without typed values, screenshot bytes, or raw action arguments
- **Task database diagnostics** — Home, Command Center, and Row-Bot Status can report workflow/agent/goal schema state, repair results, and launcher recovery guidance when workflow storage is missing or corrupt
- **Access diagnostics** — `row-bot access doctor`, request rejection logs, route-policy snapshots, Tailscale ownership checks, and session/device health remain display-safe and never serialize invitations, cookies, tokens, or credential values
- **Context diagnostics** — usage snapshots record estimated and confirmed input
  counts, effective/usable/threshold capacity, capacity source/state, model/mode,
  checkpoint revision, and prompt/tool/policy fingerprints without serializing
  the prompt or summary into diagnostic events; bounded compaction failures use
  reason codes and unexpected failures retain only the exception class
- **Document diagnostics** — queue integrity, expired leases, missing sources, staging/work orphans, partial shards, stale embeddings, and compatible legacy vectors are surfaced through Documents health and recover without reading real user data in deterministic tests
- **Frontend error reporting** — browser-side exceptions are reported back into the structured log with enough context to correlate with UI actions
- **Performance probes** — memory RSS/VMS/thread counts, event-loop lag, token-counter refresh, model settings load, Settings tab render generations, transcript rendering, FAISS rebuild, and catalog refresh timings are logged for support investigations

---

## Bundled Skills

Skills are reusable instruction packs that shape how the agent thinks and responds. Each skill is a `SKILL.md` file with YAML frontmatter (display name, icon, description, required tools, tags) and freeform instructions injected into the system prompt when enabled.

Row-Bot ships with **17 manual bundled skills** and **23 tool guides**. Manual skills are toggled from Settings; tool guides auto-activate when their linked tools are available, except under the compact custom-endpoint skill-injection policy described above.

| Skill | Description |
|-------|-------------|
| **🧠 Brain Dump** | Capture unstructured thoughts and organize them into structured notes saved to memory |
| **💻 Claude Code Delegation** | Coordinate Claude Code CLI as an external coding agent through Row-Bot's approval-gated shell workflow |
| **☀️ Daily Briefing** | Compile a morning briefing with weather, calendar, and news headlines |
| **📊 Data Analyst** | Analyze datasets, produce statistical summaries, and create insightful charts |
| **💻 Developer Coding** | Plan and implement scoped code changes in Developer Studio using repo-aware tools and approval policy |
| **🔎 Developer Review** | Review code for bugs, regressions, missing tests, and risky behavior before summarizing |
| **🚀 Developer PR Prep** | Prepare branch, test, commit, push, and PR-ready summaries for Developer workspaces |
| **🧩 Developer Custom Tools** | Design, test, and promote Custom Tools from repos or folders without over-broad command surfaces |
| **🔬 Deep Research** | Perform multi-source research on a topic and produce a structured report |
| **🎨 Design Creator** | Structured workflow for presentations, one-pagers, reports, and visual layouts in Designer Studio |
| **🗣️ Humanizer** | Write in a natural, human tone without AI-speak or corporate filler |
| **📚 Knowledge Base** | Manage the personal knowledge base across graph memories, document intelligence, and the wiki vault |
| **📋 Meeting Notes** | Turn raw notes into actionable minutes with follow-ups and clear structure |
| **🎯 Proactive Agent** | Anticipate user needs, ask clarifying questions, and self-check work at milestones |
| **🪞 Self-Reflection** | Review memory for contradictions, gaps, and stale information |
| **⚙️ Task Automation** | Design effective workflows with steps, conditions, approvals, triggers, and delivery routing |
| **🌐 Web Navigator** | Strategic patterns for browser automation, research, forms, and data extraction |

- **Claude Code Delegation** — disabled by default, this skill treats Claude Code CLI as an external coding worker while Row-Bot remains coordinator. It favors bounded `claude -p` print-mode tasks, explicit working-directory checks, `--allowedTools`, turn/budget limits, diff inspection, Row-Bot-side verification, and user approval before write-capable or destructive delegation.
- **User skills** — custom skills live in `~/.row-bot/skills/<name>/SKILL.md`; user skills with the same name as a bundled skill override it
- **In-app skill editor** — skills can be created and edited directly from Settings
- **Skills Hub install path** — Skills Hub installs third-party or user-provided skills into the same user skill library, preserving provenance while keeping bundled skills immutable
- **Per-skill enablement** — only enabled manual skills are injected into the system prompt
- **Pinned defaults** — users and status-tool actions can pin selected skills as default active guidance, while explicit composer/thread/workflow selections still narrow the prompt for a specific context
- **Per-thread, per-workflow, and composer overrides** — skill selection can be narrowed for individual threads and workflows, while chat composer controls expose explicit skill chips and slash-command activation
- **Progressive task activation** — enabled manual and plugin skills can be
  searched locally, loaded for one parent or child task, restored on reopen,
  and shown through one compact receipt; at most five automatically loaded
  skills are retained independently from pinned/manual state
- **Tool guides remain automatic** — Agents, Browser, Calendar, Chart, Computer Use, Custom Tool Builder, Designer, Developer, Email, Filesystem, Goal, Math, MCP, Shell, Telegram, Row-Bot Status, Tracker, Updater, Video, Vision, Weather, Wiki, and X guides are in the built-in set

---

## Public Docs Site & Automation

The hand-curated public landing page under `docs/` remains separate from the
generated public documentation site. Docusaurus source lives under `docs-site/`;
the reviewed static build is synchronized into selected generated directories
under `docs/` and is published through GitHub Pages when the source and artifact
merge to `main`.

- **Docusaurus source** — `docs-site/` contains the documentation application, sidebars, authored/generated MDX, Pagefind integration, brand/static assets, and local preview/build scripts
- **Comprehensive guide structure** — source pages cover getting started, app shell, chat, profiles/goals/agents, workflows, progressive tool/skill discovery, Designer and Developer Studios, integrations, settings, knowledge/wiki/provenance, operations, extension trust, mobile/native behavior, privacy, troubleshooting, concepts, and generated references
- **Operations runbooks** — canonical Remote Access and Docker/VPS guides cover single-owner authority, invitations/sessions, Tailscale and proxy trust, Compose startup, persistent credentials, backups, upgrade/rollback, recovery, and Developer/container boundaries
- **Structured coverage map** — `docs-content/metadata/ui_surfaces.yml` is the authoritative user-facing surface inventory; routes, screenshots or no-image reasons, settings/home/dialog inventories, and how-to metadata feed generation and validation
- **Isolated real UI capture** — `docs_capture.py`, `seed_real_app_demo_data.py`, and `capture_real_ui_screenshots.py` refuse the normal data directory, disable background autostart/network status checks, suppress model-settings writes during authorized real-data capture, seed neutral display-only provider/channel/plugin/MCP states, and capture stable desktop/mobile/Buddy scenarios
- **Screenshot review contract** — capture metadata records stable ids, scenarios, viewport, status, and source route; reviewers check every changed image for private data, misleading state, clipping, and legibility before marking it approved
- **Generation scripts** — `collect_inventory.py`, `generate_mdx.py`, `generate_llms_txt.py`, and templates turn source/runtime inventories into control-level references and machine-readable `llms.txt` / `llms-full.txt`
- **Searchable static output** — the Node build runs Pagefind over Docusaurus output and commits the resulting HTML, assets, screenshot copies, search index, sitemap, and machine-readable files under the generated `docs/` paths used by Pages
- **Canonical marketing routes** — the hand-curated Home, Features, Architecture, Contact, and 404 pages share navigation, metadata, responsive assets, and sitemap ownership; duplicate Docusaurus static shadow copies are excluded
- **Public-site measurement boundary** — shared marketing JavaScript initializes
  Google tag services and records desktop download, Linux install-view, and
  installation-guide actions. This runs only on the public website; application
  runtime, prompts, files, memories, tool arguments, and channels are outside
  the website event contract
- **Deterministic publication sync** — `sync_github_pages.py` refreshes only `docs/assets`, `docs/docs`, `docs/img`, `docs/oauth`, `docs/pagefind`, `docs/search`, and selected machine-readable files; it preserves `docs/index.html`, feature/contact/architecture pages, analytics, contact handling, and shared marketing assets
- **OAuth client metadata** — `docs-site/static/oauth/client-metadata.json` is published at `https://row-bot.ai/oauth/client-metadata.json` as Row-Bot's client ID for MCP sign-in: loopback redirect addresses only and no secret. A docs test checks that the published copy matches its source and names its own address
- **CI verification** — `.github/workflows/docs.yml` uses a pinned build environment, collects inventory, checks generated references, regenerates LLM files before Docusaurus, validates screenshots and source, builds a review report, runs `tests/docs`, builds Docusaurus/Pagefind, normalizes line endings, and verifies the committed Pages artifact structurally
- **Review posture** — documentation generation and publication remain source-controlled and reviewable, do not call live providers/channels/MCP servers during deterministic CI, and remain distinct from installer/release artifact generation

---

## Core Modules

Runtime code is packaged under `src/row_bot`. The paths below are package-relative unless a top-level docs, scripts, installer, or static directory is named explicitly.

| File | Purpose |
|------|---------|
| **`server.py`** + **`app.py`** | The FastAPI app run by uvicorn: start-up and shutdown hooks, `add_late_route` for the SMS and plugin webhooks, routes, middleware (GZip outside access; the event stream is never compressed or buffered), static mounts, the `/` redirect to `/app-v2/`, and the start-up sequence |
| **`frontend/`** (repository root) | The React client, the only UI, served at `/app-v2/`: conversation, Home, Settings (with Apps & Skills in `src/features/apps/`), design and code panels, and the Buddy overlay |
| **`access/`** | Single-owner deployment/request policy, HTTP/WebSocket middleware, invitations, devices, sessions, cookies, assigned-interface and trusted-origin routes, live runtime-policy mutation, managed-policy precedence, CLI/doctor, Tailscale Serve ownership, launcher control, access service/store, and authorization |
| **`mobile/`** | Access-store and access-gate compatibility adapters, owner-session cookies, pairing and session routes, and PWA endpoints |
| **`brand.py`** + **`runtime_paths.py`** | Row-Bot product identity, public naming constants, runtime path detection, and packaged/source checkout path helpers |
| **`buddy/`** | Buddy companion event bus, behavior brain, config/legacy migration, asset validation, Hatch generation, typed docked/desktop lifecycle, multi-monitor placement, turn-target capture, in-app dock, and the native desktop Buddy host (the overlay itself is the React `/app-v2/buddy-overlay` entry) |
| **`designer/`** | Designer Studio subsystem: templates, tooling, client design controls, storage, exports, previews, publishing, and asset hydration |
| **`developer/`** | Developer Studio subsystem: workspace links and child-folder registration, folder-scoped writer ownership, Git helpers, durable worktree allocation, approval policy, Docker/local runtime, sandbox state, inspector snapshots, todos, file tree, diffs, GitHub helpers, and Custom Tool internals |
| **`agent.py`** | LangGraph ReAct agent, prompt assembly, Agent Profile injection, authorized progressive tool/skill snapshot construction, tool allowlist handling, fixed-envelope and complete-input preparation/accounting, recoverable rolling compaction, checkpointed budget hooks/finalization and orphan-only repair, runtime readiness routing, chat-only execution, provider/reasoning transcript normalization, separated answer/thinking streams, context events, interrupt handling, cache clearing, and background execution integration |
| **`agent_budget.py`** + **`agent_settings.py`** | Checkpoint-safe model-iteration budgets, no-progress digests, exactly-once terminal finalization, validated application-wide work/delegation limits, and atomic `agent_settings.json` persistence |
| **`agent_profiles.py`** + **`agent_context.py`** + **`agent_tool_catalog.py`** | Built-in/user Agent Profile registry, profile persistence, profile context assembly, policy blocks, profile search/selection helpers, and tool catalog metadata for scoped delegation |
| **`agent_orchestrator.py`** | Versioned parent-led orchestration, required/detached members, dependencies/waves, ordered thread events, group joins, initial parent continuation snapshots, parent leases/checkpoints, approval/steering resume, orphan-only parent repair, transient retry, stop, exactly-once finalization/delivery, activity projections, and restart repair |
| **`agent_runner.py`** + **`agent_runs.py`** + **`agent_run_messages.py`** | Durable Agent Run FIFO/capacity queue, child-agent nesting/active-time lifecycle, orchestration membership, settings snapshots and model-iteration progress, parent-thread lifecycle/approval/completion messages, run events, parent/child edges, generation-linked stop/wait/resume state, workspace-keyed write locks, stale-run recovery, and shared Agent Run/orchestration tables in `tasks.db` |
| **`approval_messages.py`** | Normalized approval payloads, model-reason preference, redaction/truncation, compact channel/mobile rendering, and display-safe source labels |
| **`cancellation.py`** + **`process_cancellation.py`** | Generation-scoped cleanup registration, provider/tool/browser/Computer Use/process Stop propagation, process-group termination, file-backed output capture for detached descendants, bounded timeout handling, and cancellation results |
| **`automation/`** + **`browser/`** + **`tools/browser_tool.py`** | Shared immutable observation/receipt/error/activity contracts plus the separately owned managed Browser policy, redacted history, exact Playwright/Chromium runtime, opaque task/page/snapshot handle lifecycle, bounded projection, approval-bound actions, thin receipts, one-restart recovery, popup ownership, and provider-neutral tool adapter |
| **`goals.py`** | Thread-scoped Goal Mode state, goal commands, progress/evidence/blocker tracking, continuation prompts, verifier decisions, and synchronization with Agent Run status |
| **`approval_policy.py`** + **`tools/approval_gate.py`** | Unified approval modes and tool-level approval gate helpers for chat, Developer, workflows, channels, and promoted tools |
| **`threads.py`** | SQLite-backed thread metadata, deletion-aware LangGraph checkpoint writes, checkpoint transcript helpers, revision-validated rolling-summary and context-usage persistence, presentation-only thread events and channel claims, per-thread drafts/media storage, model/profile overrides, provider-qualified reasoning selections, and explicit deterministic-thread recreation hooks |
| **`thread_cleanup.py`** | Cross-subsystem idempotent conversation deletion, active-producer/write guards, generation and recursive child cancellation, ownership-aware Designer/Developer/workflow cleanup, managed-path confinement, typed single/bulk results, provable orphan repair, stale temporary cleanup, and thresholded SQLite compaction |
| **`memory.py`** | Backward-compatible memory wrapper that maps legacy memory calls onto the knowledge graph implementation |
| **`memory_policy.py`** + **`memory_evolution.py`** | Bounded auto-recall scoring/filtering/tracing plus memory status, tier, confidence, evidence, review, superseding, archival, and evolution journal helpers |
| **`knowledge_graph.py`** | Entity/relation store, FAISS and FTS5 recall, NetworkX traversal, deduplication, relation normalization, recall reinforcement, and graph stats |
| **`wiki_vault.py`** | Obsidian-compatible markdown vault export, text-stable entity-ID frontmatter, indexing, search, and conversation export |
| **`dream_cycle.py`** | Nightly graph refinement engine: merges, enrichment, decay, relation inference, insights analysis, proposal seeding, and journal logging |
| **`evolution.py`** | Controlled self-evolution proposal store, validation, action runs, rejection memory, feedback reports, skill mutation bounds, and curator dry-runs |
| **`document_uploads.py`** + **`document_jobs.py`** | Bounded streamed staging, hash/dedup identity, durable SQLite batches/jobs, transitions, leases, progress, pause/cancel/retry, restart/orphan recovery, and single-flight supervisor |
| **`document_index.py`** | Bounded per-document vector segments, atomic corpus manifests, deterministic current/legacy top-k retrieval, stale exclusion, ID-scoped removal, rebuild, cache release, and index health |
| **`document_extraction.py`** | Resumable rolling-map/hierarchical-reduce document extraction, persisted intermediate summaries, cancellation, provider-failure isolation, and idempotent graph/wiki/document finalization |
| **`models.py`** | Local model compatibility facades, versioned exact-value Auto/fixed context policy and migration, 64K local Auto target, custom server-managed capacity, native/requested/observed/fallback capacity resolution, usable-input and compaction thresholds, coalesced OpenCode gateway/models.dev discovery, Quick Choices, provider detection, reasoning-aware model factories, and legacy model APIs |
| **`prompt_context.py`** + **`prompt_cache.py`** | Prompt section assembly, stable/ephemeral section inventory, direct-Anthropic prompt-cache marker gating, stable fingerprint reporting, and provider cache usage normalization |
| **`providers/`** | Provider-scoped auth/secret resolution, normalized model catalogs, provider-isolated last-known-good catalog refresh, native Ollama capability precedence, exact-model capability/reasoning resolution, OpenCode native route metadata, Gemini tool-schema compatibility, Atlas Cloud, Requesty, Claude Subscription, xAI Grok OAuth, live xAI image-generation parameter discovery/cache/request helpers, provider-qualified resolution, model-scoped readiness/probes, custom endpoint profiles, cancellable reasoning-aware runtime construction, one-shot explicit-reasoning fallback, phased OpenAI-compatible timeout/pre-stream retry, and display-safe provider status |
| **`embedding_config.py`** + **`embedding_providers.py`** | Embedding provider selection, strict cache-only local loading with download-matching snapshot filters, explicit download/repair, shared asynchronous provider state, structured recall fallback, local/cloud backends, vector metadata, and stale-index detection |
| **`documents.py`** | Document loading/chunking facade, bounded shard build/publication, retrieval compatibility, document records, source retirement, per-document cleanup, and vector reset/rebuild |
| **`voice/__init__.py`** | Classic local microphone state machine, faster-whisper and selected SenseVoice dispatch, explicit local model loading, and persisted local voice settings |
| **`voice/`** | Realtime voice runtime, provider contracts, OpenAI realtime client, per-request speech provider resolution (`voice/providers.py`), browser-local decoding/transcription/session output, Talk and Dictation transports, verified FunASR/SenseVoice installation and CPU provider, action dispatch, agent bridge, and speech policy |
| **`tts.py`** | Kokoro text-to-speech integration, voice catalog, and streaming playback |
| **`vision.py`** | Camera capture, screen capture, and workspace image analysis via local or provider vision models |
| **`computer_use/`** + **`tools/computer_use_tool.py`** | Pinned Cua 0.20.0 manifest/private platform-profile client, versioned disclosure/install/readiness, action policy, exclusive target-window service, opaque generation-bound apps/elements, selected/document-aware projection, semantic filtering, function-first editing, bounded delivery/verification/focus recovery, macOS permission recovery, and the live-control state the React card shows |
| **`data_reader.py`** | Shared structured-data loader for CSV, TSV, Excel, JSON, and JSONL |
| **`data_paths.py`** | Shared Row-Bot data-directory and SQLite path resolution for tasks, memory, threads, access/mobile compatibility, diagnostics, backup, and recovery commands |
| **`docs_capture.py`** | App-side helpers for seeded real UI documentation capture and screenshot automation |
| **`launcher.py`** | Desktop/server launcher, `serve` and `access` CLI integration, host/port/deployment resolution, native/tray selection, splash/window picker, authenticated child environment, loopback-only restart/shutdown control, main/Buddy native-window lifecycle and attested bridges, DPI/placement recovery, logging, macOS native tray host, and DB-family recovery commands |
| **`install_layout.py`** | The per-user install layout (`versions/<v>` or Linux `releases/<v>`, atomic `state.json`), the relaunch exit code 75, the launch loop guard and rollback, shared with the native launchers |
| **`updater.py`** + **`updates/`** | Release checks, the background update engine (plan from the release's lock export, hash-checked downloads, staging in a cloned runtime, self-test, switch, Repair, cleanup), the restart guard, and the host-applied mode (`ROW_BOT_UPDATES=external`) |
| **`stability.py`** | Asyncio/thread exception hooks, memory snapshots, event-loop lag logging, and crash diagnostics |
| **`startup_diagnostics.py`** | Early startup probes for optional native packages that can break app import/startup when partially installed |
| **`api_keys.py`** + **`secret_store.py`** + **`account_tokens.py`** | API key storage/retrieval, Google and X sign-ins kept only in the keychain (moved from earlier token files after a verified read-back), OS-keyring backend, metadata-only local files, legacy plaintext migration, allowlisted read-only server secret files, encrypted persistent server records keyed from a separate mount, and session-only fallback when no secure backend is configured |
| **`identity.py`** | Assistant name, personality, and self-improvement preference storage with sanitization |
| **`self_knowledge.py`** | Capability manifest, identity-line builder, live runtime state builder, and prompt-time self-knowledge assembly |
| **`insights.py`** | Structured insight store with dedup, pruning, pin/dismiss/apply state, and last-analysis tracking |
| **`prompts.py`** | Centralized prompt templates including summarization, extraction, and dream-insights analysis |
| **`memory_extraction.py`** | Background conversation scan that extracts entities and relations the live agent did not save |
| **`skills.py`** | Discovery, loading, enablement state, pinned defaults, override, and prompt-building for manual skills and tool guides |
| **`capability_search.py`** + **`skill_discovery.py`** + **`skills_activation.py`** + **`slash_commands.py`** | Deterministic local capability ranking, unified enabled manual/plugin skill snapshots, safe progressive search/load bridges and reference confinement, persistent capped per-task automatic activation, pinned/manual defaults, explicit skill commands, draft suggestions, disabled-skill handling, and slash-command parsing |
| **`skills_hub/`** | Skills Hub source adapters, import detection, installers, provenance, scanner, search index, source registry, and catalog models |
| **`bundled_skills/`** | 17 built-in manual skills as `SKILL.md` packages |
| **`tool_guides/`** | 23 built-in tool-specific auto-activation guides |
| **`tasks.py`** | Workflow engine, SQLite persistence, schema validation/repair, APScheduler scheduling, profile-first workflow migration, pipeline execution, run history, safety mode, delivery routing, thread-owned live-state cleanup with retained audit scrubbing, and shared storage connection used by Agent Profiles/Runs/Goals/Developer worktrees |
| **`notifications.py`** | Unified desktop, sound, and toast notification system |
| **`channels/`** | Channel ABC, registry, shared streaming/finalization engine, orchestration-aware delivery, durable thread notifications, checkpoint persistence, media helpers, auth/secret-file helpers, approval routing, command handling, tool generation, plugin-channel bridge integration, and bundled channel adapters |
| **`tunnel.py`** + **`owned_processes.py`** | Tunnel provider abstraction, ngrok integration, registered-origin runtime policy, exact owned-origin cleanup, and lifecycle manager; Tailscale Serve remains in `access/tailscale.py`. `owned_processes.py` records the ngrok agents and local app programs Row-Bot starts so a later start stops only those a crashed run provably owned |
| **`tools/agent_tool.py`** + **`tools/goal_tool.py`** | Child-agent delegation/status/wait/stop/profile/promotion tools plus Goal Mode progress/status tools |
| **`tools/row_bot_status_tool.py`** | Self-introspection and controlled self-management tool, including provider/media diagnostics, agent/goal reporting, skill pinning, and controlled self-evolution proposal operations |
| **`tools/developer_tool.py`** + **`tools/custom_tool_builder_tool.py`** | Developer workspace operations plus hardened conversational Custom Tool creation/testing/promotion surface |
| **`tools/calendar_tool.py`** | Request-scoped Google Calendar services, single-flight OAuth refresh, serialized mutations, bulk create, transient retry, timeout reconciliation, and typed Calendar operations |
| **`tools/`** + **`designer/tool.py`** | Self-registering core tool modules, registry, persisted external loading mode, immutable external capability records, bounded/sanitized manifests, schema-validating search/invoke bridges, base classes, Wikipedia recovery behavior, and LangChain tool conversion |
| **`plugins/`** | Plugin System v2 runtime, marketplace client, manifest validation, security scanner, health checks, public API, channel runtime bridge, webhooks, Bot Framework auth helpers, MCP bridge, Agent Plugins 1.0.0 portable adapter, pinned Hermes catalog inspection, lifecycle review, devtools, templates, and settings integration |
| **`mcp_client/`** | External Model Context Protocol client plus managed runtime requirements: config and explicit targets, runtime sessions, curated recipes and the shipped Registry snapshot, OAuth sign-in and keychain credentials, 5.0 key migration, locked npm/PyPI/container/MCPB package preparation, Node/uv installation, verified Playwright-matched Browser runtime reuse, safety classification, diagnostics, result normalization, and wrappers that enter progressive or eager external loading; private Cua transport remains outside the external MCP registry |
| **`integrations/`** + **`application/client_integrations.py`** | Apps & Skills: app identities, catalog sources and the local Registry index, explicit catalog updates and schedule, icons, owner facts and status, install plans, access presets, declared inputs, apps in chats and suggestions, MCP Apps views, built-in ways, the Composio broker, Windows connectors, picked files, workflow templates, and the one safe fetch path, served as `/api/v1/integrations`; `application/client_mcp_auth.py` runs MCP sign-in |
| **`migration/`** | Hermes/OpenClaw migration models, redaction, source detection, dry-run planning, realistic fixtures, guarded apply/report generation, and migration tests |
| **`deploy/docker/`** + **`deploy/reverse-proxy/`** + **`deploy/systemd/`** | Official hardened server image, Compose release/source/VPS/secret variants, persistent credential-key initialization, Caddy proxy, systemd lifecycle, and operator runbook |
| **`.github/workflows/container.yml`** + **`scripts/smoke_docker_server.py`** | Native amd64/arm64 image verification, release identity checks, owned-resource smoke testing with stable readiness, functional deadlines, GET-only transient retry and bounded redacted diagnostics, GHCR version/latest manifest publication, and secret-safe failure handling |
| **`docs-site/`** + **`docs-content/`** + **`scripts/docs/`** | Public docs source, canonical operations guides, coverage metadata, generated MDX/control references, isolated real UI screenshot capture, validation/review, LLM text generation, Pagefind search build, and deterministic GitHub Pages synchronization |
| **`static/`** | Bundled frontend assets such as Mermaid, graph/visualization helpers, and Buddy runtime/motion assets |
| **`version.py`** | Single source of truth for the current Row-Bot version, located at `src/row_bot/version.py` |

---

## Data Storage

All user data is stored under `~/.row-bot/` (or `%USERPROFILE%\\.row-bot\\` on Windows) unless `ROW_BOT_DATA_DIR` is set.

```text
~/.row-bot/
├── threads.db                     # Conversation history, LangGraph checkpoints, per-model reasoning choices, per-chat app switches, context usage/summary state, and presentation-only thread events
├── media/                         # Per-thread media files and sidecar metadata
├── tasks.db                       # Workflows, schedules, retained run audits, Agent Profiles/Runs/orchestrations, thread goals, Developer worktree/recovery ownership, write locks, approvals, durable channel notification intents, and client command admissions (including Apps install plans)
├── memory.db                      # Knowledge graph entities and relations
├── memory_vectors/                # FAISS vectors for semantic memory recall
├── memory_recall_trace.json       # Recent auto-recall decisions, semantic fallback/timing, and include/reject diagnostics
├── memory_evolution_journal.json  # Memory status/tier/review/superseding/audit changes
├── memory_extraction_state.json   # Last extraction metadata
├── extraction_journal.json        # Memory extraction journal
├── dream_config.json              # Dream Cycle settings
├── dream_journal.json             # Dream Cycle run log
├── dream_rejections.json          # Rejected inference-pair cache
├── insights.json                  # Structured insight store
├── controlled_evolution.json      # Controlled self-evolution proposals, action runs, rejection memory, and curator reports
├── feedback_reports/              # Redacted local feedback reports generated from controlled proposals
├── evolution_backups/             # Rollback references for controlled skill patch proposals
├── api_keys.json                  # API key metadata only; raw key values live in the OS credential store when available
├── cloud_config.json              # Legacy provider-model pinning compatibility data
├── providers.json                 # Provider metadata, Quick Choices, compatibility profiles, runtime/vision probe results, OAuth client-id diagnostics, model-count status, and credential fingerprints only
├── model_settings.json            # Current model, context policy v3 exact Auto/fixed modes, advanced provider/custom cap, and compatibility state
├── model_catalog_cache.json        # Background-refreshed provider/local-runtime model catalog rows and refresh diagnostics
├── context_catalog_cache.json      # Cached context-window metadata used before live provider refresh
├── embedding_config.json           # Active embedding provider/model settings
├── voice_settings.json             # Local Whisper selection and verified SenseVoice snapshot path
├── cache/
│   └── sensevoice/                 # Explicitly downloaded and verified local SenseVoice snapshots
├── document_ingestion/
│   ├── jobs.db                     # Durable document batches/jobs, leases, progress, content records, and resumable map/reduce summaries
│   ├── staging/                    # Bounded in-progress upload files
│   ├── work/                       # Unpublished index/extraction work owned by active jobs
│   └── completed/                  # Retained original source files for indexed documents
├── document_index/
│   ├── manifest.json               # Atomically published corpus/document shard inventory
│   ├── documents/                  # Per-document bounded FAISS segments and metadata
│   └── legacy_tombstones.json      # Legacy vector rows intentionally hidden after document removal
├── agent_settings.json             # Application-wide work rounds, child nesting/concurrency, and optional active-time limit
├── computer_use_settings.json      # Cua disclosure version, verified readiness state, and optional reviewed system-binary metadata
├── app_config.json                # Onboarding and first-run flags
├── user_config.json               # Avatar preferences, identity, and self-improvement settings
├── buddy_config.json              # Buddy appearance plus canonical dock/desktop, visibility, collapse, and overlay position state
├── channels_config.json           # Channel enablement and per-channel config
├── mobile.db                      # Single-owner instance, invitation, device, session, revocation, migration, and display-safe access audit records
├── access_routes.json             # Atomic local-only/LAN listen selection plus exact UI-managed trusted origins
├── tailscale_serve_ownership.json # Exact Row-Bot-owned private Serve route fingerprint and target
├── secure-secrets/                # Encrypted provider/account records when a persistent server key is mounted
├── developer/
│   ├── workspaces.json             # Developer workspace links, approval mode, execution mode, sandbox image/network settings
│   ├── tool_capsules.json          # Registered Custom Tools and promotion/enablement metadata
│   ├── custom_tool_drafts.json     # Conversational Custom Tool Builder draft state
│   └── sandboxes/                  # Docker shadow workspaces and per-workspace sandbox state
├── shell_history.json             # Per-thread shell history
├── skills_config.json             # Manual skill enable/disable state
├── skills_activation.json         # Per-task pinned/manual/disabled/dismissed and capped automatically loaded skill state
├── skills/                        # User-installed skills; .hub/ stores Skills Hub lockfile, audit log, and quarantine
├── mcp_servers.json               # External MCP server config, global switch, tool enablement, approvals, access presets, declared inputs, and credential references (keys and sign-ins live in the system keychain)
├── mcp_packages/                  # Reviewed, integrity-checked npm/PyPI/MCPB package trees bound to their connections
├── catalogs/                      # Local Registry FTS5 index generations and pointer, catalog update state and schedule, Apps settings, cached Registry icons, Windows connectors list
├── integration_uploads/           # Privately staged skill/package archives and .mcpb bundles picked in Apps & Skills
├── plugin_data/                   # One data folder per installed portable package
├── runtime/                       # Ledgers of ngrok agents and local app programs Row-Bot started, for crash cleanup
├── migration-reports/             # Redacted migration plans, results, summaries, and archive snapshots
├── migration-backups/             # Pre-migration backups of overwritten target files
├── runtimes/                      # Explicitly installed user-space runtimes for Browser/MCP helpers and Computer Use
│   ├── playwright-chrome/         # Python Playwright-matched Chromium, atomic manifest, and retained prior candidate
│   └── cua-driver/                # Pinned, checksum-verified private Cua executable/app bundle and install manifest
├── skill_versions/                # Skill patch backups for skill hub and controlled self-evolution flows
├── row_bot_app.log                  # Structured application log
├── splash.log                     # Splash-screen diagnostics
├── inbox/                         # Files received via messaging channels
├── browser_profile/               # Persistent managed Browser profile, cookies, login state, and local storage
├── browser_history.json           # Thread-keyed display-safe Browser history with queries, fragments, typed values, and sensitive action payloads redacted
├── designer/
│   ├── projects/                  # Designer project JSON files
│   ├── references/                # Designer source/reference uploads
│   ├── assets/                    # Persistent project assets
│   ├── history/                   # Project snapshot/undo history removed only with the owning design
│   └── published/                 # Published HTML bundles and shareable output
├── tracker/
│   ├── tracker.db                 # Habit and health tracker database
│   └── exports/                   # CSV exports for tracker charts
├── vector_store/                  # Legacy monolithic document vectors retained for compatible read/migration
│   └── embedding_metadata.json     # Legacy embedding provider/dimension metadata for stale-index detection
├── gmail/                         # Earlier Google sign-in and client files, moved into the system keychain at start
├── calendar/                      # Earlier Calendar sign-in file, removed once the keychain holds the same grant
├── wiki/                          # Obsidian-compatible markdown vault export
├── x/                             # X API tier metadata (the sign-in lives in the system keychain)
├── installed_plugins/             # Marketplace-installed plugins
├── plugin_state.json              # Plugin config, marketplace metadata, health, settings, and enablement state
├── plugin_secrets.json            # Plugin API-key metadata only; raw key values live in the OS credential store when available
├── recovery/                      # Backups created by task/local DB reset and restore helpers
└── kokoro/                        # Kokoro TTS model and voice files
```

> Override the data directory by setting the `ROW_BOT_DATA_DIR` environment variable.

> The official Compose encryption key lives outside `/data` at
> `/run/secrets/ROW_BOT_SECRET_STORE_KEY` in the separate `row_bot_secrets`
> volume. Back up that key volume and the data volume together; the encrypted
> records in `secure-secrets/` are intentionally unreadable without the key.

---

## Comparison with Other Tools

### Why not just use another open-source assistant?

Most open-source AI assistants are still **developer tools disguised as products** — CLI-first and config-file-driven, with manual dependency and deployment assembly before the first useful prompt.

**Row-Bot is different.** It is packaged as a native desktop experience with one-click installers for Windows and macOS, a one-line Linux installer backed by a verified XDG tarball, and an optional official hardened Docker/VPS server path. Local-first defaults, authenticated multi-device access, context-aware long conversations, a native Buddy overlay, managed visible Browser Automation, opt-in native Computer Use, ownership-aware conversation cleanup, and a GUI expose models, progressively loaded tools and skills, Goal Mode, Agent Profiles, durable parent-led orchestration, workflows, channels, Designer Studio, Developer Studio, Skills Hub, Custom Tools, controlled self-evolution, and memory without requiring terminal fluency.

### Why not just use ChatGPT?

| | ChatGPT / Claude / Gemini | Row-Bot |
|---|---|---|
| **Your data** | Stored on provider servers, subject to their privacy policies | Stays on your machine. With opt-in provider/custom models, only the current conversation and model-visible tool context go to the selected endpoint; memories, files, designer projects, and history remain local unless explicitly included |
| **Conversations** | Provider-owned chat history | Local SQLite-backed threads with per-model reasoning controls, complete-input metering, fixed-envelope checks, recoverable rolling compaction, durable presentation events, managed Markdown/Unicode PDF export, parent-only library counts, and race-safe ownership-aware deletion |
| **Remote access** | Provider-hosted account and cloud relay | Direct connection to your running Row-Bot desktop/server through local, Tailscale, SSH, assigned-interface, or exact trusted HTTP(S) routes, protected by one-time invitations, revocable owner sessions, runtime-updated exact-origin gates, and local auth storage |
| **Cost** | Subscription or provider billing | Free with local models; provider/custom usage is upstream API billing, self-hosted infrastructure, or ChatGPT / Claude / xAI Grok subscription access only when you opt in |
| **Memory** | Limited, opaque, provider-controlled | Personal knowledge graph with entities, relations, bounded recall, audit/review states, visualization, wiki export, and background refinement |
| **Agent orchestration** | One assistant persona with limited delegation visibility | Goal Mode, Agent Profiles, one authoritative parent with required/detached children, dependencies, live multi-wave joins, folder-scoped parallel writers, steering, approvals, orphan-only parent repair, retry/recovery, exactly-once finals, checkpoint-safe budgets, configurable capacity limits, and promoted Agent-run workflows stay local and reviewable |
| **Tools** | Limited app integrations and provider-defined plug-ins | 30+ directly bound core tools plus locally searched enabled MCP, plugin, Custom Tool, channel, and skill catalogs under unchanged profile/approval/workspace boundaries; Browser and native Computer Use retain separate engines with bounded shared receipt/error/activity contracts; eager compatibility remains available |
| **Customization** | Pick a model and maybe a custom instruction | Swap provider-qualified models per thread, profile, workflow, child-agent run, or Developer workspace, choose each model's exact reasoning mode and context cap, use live model-published xAI image quality metadata, configure name and personality, choose Auto/eager external capability loading, pin or progressively load task skills, build workflows, install Skills Hub packages, create Custom Tools, and use controlled self-evolution proposals |
| **Voice** | Usually cloud-processed | Local faster-whisper or explicitly installed offline FunASR/SenseVoice STT plus Kokoro TTS, with a separate realtime voice runtime for provider-backed conversational sessions |
| **Availability** | Internet required | Local models work offline; hosted providers and custom endpoints are optional |

> **Bottom line:** cloud assistants rent you access to someone else's system. Row-Bot gives you **personal AI sovereignty** — local durable state, provider choice when you want it, and all of your long-lived data under your own control.

### How is Row-Bot different from OpenClaw?

[OpenClaw](https://github.com/openclaw/openclaw) is a strong open-source personal assistant aimed at multi-channel delivery and developer-centric workflows. The two projects overlap in ambition but optimize for different users.

| | Row-Bot | OpenClaw |
|---|---|---|
| **Getting started** | One-click installers and GUI-first setup on Windows and macOS, plus one-line Linux install with browser-first launch | CLI-oriented install flow and heavier terminal expectations |
| **Model routing** | Local-first data with local, hosted, OpenCode, OpenRouter, Atlas Cloud, xAI Grok OAuth, ChatGPT / Codex, Claude Subscription, Ollama Cloud, provider-scoped live catalogs, native OpenCode transport discovery, exact reasoning/context controls, model-scoped probes, chat-only fallbacks, and phased OpenAI-compatible transport limits in one GUI | More cloud-first in typical setups |
| **Agent orchestration** | Goal Mode, Agent Profiles, durable parent-led required/detached child groups, dependencies, live joins, folder-scoped writer locks, steering, approvals, orphan-only checkpoint repair, retry/recovery, checkpoint-safe limits, profile/tool allowlists, and Agent-run workflow promotion | Different orchestration model with less desktop-first profile/goal visibility |
| **Memory** | Typed personal knowledge graph with bounded recall, audit/review states, visualization, wiki export, and structured relations | Simpler text-centric memory patterns |
| **Knowledge refinement** | 5-phase Dream Cycle with merge, enrich, decay, infer, and insight passes | Experimental dreaming-style memory promotion flows |
| **Document intelligence** | Bounded durable uploads, content dedup, atomic sharded retrieval, resumable extraction, queue recovery/controls, and structured graph provenance | Strong workspace tools but less graph-centric document knowledge modeling |
| **Designer / Canvas** | Designer Studio for decks, one-pagers, reports, published links, plus inline Mermaid and Plotly rendering | A2UI-style interactive workspace focus |
| **Developer / Code** | Developer Studio for Git workspaces with code threads, explicit child-folder assignment, folder-scoped parallel writer ownership, approval modes, file tree, todos, diffs, tests, GitHub/PR prep, worktrees, and optional Docker shadow sandbox | Developer-heavy CLI and terminal-first workflows |
| **Tools** | 30+ core tools plus Agent/Goal tools, Developer-native tools, managed visible Browser Automation, opt-in native Computer Use, Skills Hub, Custom Tool Builder, promoted Custom Tools, and auto-generated channel tools, with local progressive discovery for enabled MCP/plugin/Custom Tool/channel capabilities and per-task skills | Broad built-in toolset with different emphasis |
| **Messaging channels** | 5 bundled channels with platform-aware live streaming/edit fallback, media handling, interactive/text approvals, durable terminal notices, and a sidebar monitor | Wider channel catalog and gateway focus |
| **Autonomous workflows** | Step-based workflows with approvals, conditions, triggers, concurrency groups, safety modes, Agent Profile overrides, and promotion from completed Agent Runs | Strong channel routing and automation, different orchestration model |
| **Desktop and server experience** | Native Windows/macOS app with tray, drag-to-undock Buddy overlay, setup, responsive Model/Thinking/Approval composer controls, context meter, explicit managed Chromium runtime, and opt-in Computer Use; Linux browser-first package; authenticated full/compact remote layouts with exact trusted-address management; and an official hardened multi-architecture Docker/VPS path | More developer-first and channel-first in practice |
| **Privacy posture** | All durable state local; no Row-Bot servers for your data; the only first-party telemetry is install stats (a fixed payload: random ID, version, OS), on by default, documented, and off in one click or with `ROW_BOT_INSTALL_COUNT=0`; optional Cua Driver telemetry is separately disclosed and consent-gated | Self-hostable and privacy-conscious, but with a different operational model |

> **In short:** OpenClaw is an excellent multi-channel gateway for developer-heavy setups. Row-Bot is optimized for **personal AI sovereignty** — local-first memory, structured knowledge, visible goals, reusable Agent Profiles, durable parent-led orchestration, integrated design and code workspaces, authenticated owner access, user-created tools, configurable self-knowledge, and native desktop plus optional server operation without requiring the terminal as the primary product surface.
