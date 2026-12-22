"""The everyday computer-use suite (5.6 program S1): 28 tasks across the apps people use, their fixture
files, a checker per task, and a live runner that times each task on a chosen Row-Bot build.

    uv run python scripts/computer_use_suite.py --help

Live runs drive the real desktop: only with the owner at the screen, on a scratch data folder, never the
owner's own Row-Bot profile. Deterministic tests of the checkers, the timing parse and the scrub live in
``tests/subsystem/computer_use/test_suite_harness.py``.

Run book:

- Tell the owner just before anything starts on their screen and as soon as it is over; stop at once when they
  say stop. Every process a run starts is stopped by its PID; none is left running.
- Cards (``card_guard``), under ``--approval auto``: the reviewer answers ordinary cards. A card the reviewer
  hands to the person is answered Yes only when the suite expects it: an app's first use when the app is one of
  the suite's own (``SUITE_APPS``: File Explorer, Word, Excel, PowerPoint, Outlook, Edge and its print dialog,
  Settings, Paint, Media Player, Notepad, the test installer, Teams, WhatsApp), or a file action whose every
  path is inside the suite folder and that deletes nothing. Every other card is answered No and written down:
  anything outside the suite folder, any delete, a change of settings, an account, Send, Post or Pay, a command,
  and every question. Send, Post, Pay, book, account and delete cards are answered No even before the reviewer.
- Settings: a task that changes one of the owner's settings names it (``Task.changes``: T16 the theme, T18
  Night light); the runner writes back any that differ as soon as the task ends, however it ends.
- Never change a system setting of the owner's (ForegroundLockTimeout or any other) to make a task pass.
"""
