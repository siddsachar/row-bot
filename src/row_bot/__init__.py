"""Row-Bot runtime package."""

import os
from pathlib import Path

# Hugging Face's libraries report usage unless this is set before they are imported (``hugging_face.no_hub_telemetry``
# says what). Every way Row-Bot starts, and each of its own processes, imports this package first; the programs it
# starts inherit it.
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"


def with_code_on_path(env: dict[str, str]) -> dict[str, str]:
    """``env`` for a child that runs ``python -m row_bot.…``: the folder holding Row-Bot's code goes first on its
    path. The bundled Python on macOS and Linux doesn't add it (Windows' embedded Python lists it itself), and the
    child's own folder (a sandbox's workspace, the server's) doesn't hold it (G22)."""
    code = str(Path(__file__).resolve().parent.parent)
    rest = [entry for entry in env.get("PYTHONPATH", "").split(os.pathsep) if entry and entry != code]
    return {**env, "PYTHONPATH": os.pathsep.join([code, *rest])}
