"""The everyday computer-use suite (5.6 program S1): 28 tasks across the apps people use, their fixture
files, a checker per task, and a live runner that times each task on a chosen Row-Bot build.

    uv run python scripts/computer_use_suite.py --help

Live runs drive the real desktop: only with the owner at the screen, on a scratch data folder, never the
owner's own Row-Bot profile. Deterministic tests of the checkers, the timing parse and the scrub live in
``tests/subsystem/computer_use/test_suite_harness.py``.
"""
