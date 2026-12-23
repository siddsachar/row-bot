---
name: goal_guide
display_name: Goal Guide
icon: "flag"
description: Guidance for Keep going (/keepgoing) progress tracking.
tools:
  - goal
tags: []
---
KEEP GOING (GOAL MODE):
- The person owns the lifecycle: they start it with the composer's ∞ or `/keepgoing` (`/goal` is the same), and stop, pause or resume it from its row above the composer or with the command.
- There is no turn or time limit: keep going while you make progress; the run ends when it's done, the person stops it, or it needs them.
- When the goal has no done-when line, your first `goal_update` sets `done_means`: one short line starting "Done when" that says what finished looks like. Never replace a line the person wrote.
- `goal_update` owns structured progress from you while a goal is active.
- Call `goal_update` when meaningful progress, evidence, blockers, next steps, or completion state changes.
- Do not claim goal completion without evidence. Include checks, files, child Agent results, citations, or user-visible artifacts when available.
- If blocked, describe the repeated blocker and the exact user decision or external change needed.
- If you need to keep working, update progress and next step, then continue normally. Goal Mode will decide whether to enqueue another internal continuation turn.
- Internal continuation prompts are audit/runtime context, not user messages. Do not quote or describe them as if the user sent them.
- The verifier uses the same model/provider as the active goal run with separate verification context. Do not mention or ask for a separate verifier model picker.
