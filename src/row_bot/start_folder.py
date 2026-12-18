"""The folder the person is in: the paths they type count from there.

The programs that start Row-Bot run Python in the version's ``app`` folder and say where they were started in
``ROW_BOT_START_DIR``. Read literally, ``row-bot run --output-dir out`` would write inside the installed app.
"""
from __future__ import annotations

import os
from pathlib import Path

ENV = "ROW_BOT_START_DIR"
# Folders a person may name in the environment instead of an option, and Playwright's, which the programs that
# start Row-Bot name from the data folder ("0" is Playwright's own word).
_FOLDER_VARIABLES = ("ROW_BOT_DATA_DIR", "ROW_BOT_WORKSPACE", "ROW_BOT_DOWNLOADS_DIR", "PLAYWRIGHT_BROWSERS_PATH")

_folder = ""


def adopt() -> None:
    """Take the start folder out of the environment, before anything reads a path.

    What Row-Bot starts later never sees it: a ``row-bot run`` typed in Row-Bot's own terminal counts from the
    folder that terminal is in.
    """
    global _folder
    _folder = os.environ.pop(ENV, "")
    for name in _FOLDER_VARIABLES:
        value = os.environ.get(name, "").strip()
        if value not in {"", "0"} and not os.path.isabs(os.path.expanduser(value)):
            os.environ[name] = typed_path(value)


def typed_path(value: str) -> str:
    """The full path of *value* as the person typed it, or "" for none; an argparse ``type``."""
    return value and str(Path(_folder or os.getcwd(), os.path.expanduser(value)).resolve())


__all__ = ["ENV", "adopt", "typed_path"]
