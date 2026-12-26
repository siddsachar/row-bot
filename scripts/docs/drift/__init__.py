"""Drift checks: the public docs against the code they describe (PLAN T1, C1-C5, C8, C12).

Each module checks one kind of claim a page makes about the app (a Settings path, a button's
label, an environment variable, a command) against the code, offline and in seconds. ``run.py``
runs them all; ``docs-content/metadata/drift.yml`` lists what is allowed on purpose and what was
already wrong when a check was added.
"""
