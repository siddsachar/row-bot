"""Local speech and memory search in one process, as in Row-Bot's server with a cloud search model."""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tests.fixtures.search_5_5_1 import unpack

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

BOTH_IN_ONE_PROCESS = """
    import json, sys
    from row_bot import embedding_config, wiki_vault
    import row_bot.knowledge_graph as kg
    from tests.fixtures.search_5_5_1 import MODEL, FixtureEmbeddings

    # As with a cloud search model: the vectors come from elsewhere, so no local model brings its libraries.
    embedding_config.get_embedding_config = lambda: {"batch_size": 32}
    embedding_config.active_embedding_metadata = lambda *a, **k: dict(MODEL)
    kg._get_embedding_model = lambda **k: FixtureEmbeddings()
    wiki_vault.is_enabled = lambda: False

    def search():
        assert len(kg.semantic_search("tea", top_k=3, threshold=-1)) == 3

    def whisper():
        import faster_whisper, torch
        torch.ones(400, 400) @ torch.ones(400, 400)

    for step in sys.argv[1].split():
        {"search": search, "whisper": whisper}[step]()
    assert "sklearn" not in sys.modules, "scikit-learn switches OpenMP's check for two copies off"
    print("both work")
"""


@pytest.mark.parametrize("order", ["search whisper search", "whisper search whisper"])
def test_whisper_and_a_memory_search_share_one_process(tmp_path, order):
    """On a Mac, FAISS's and torch's own copies of OpenMP ended the server as soon as both had started."""
    data = unpack(tmp_path / "data")
    root = Path(__file__).parents[3]
    environment = {name: value for name, value in os.environ.items() if not name.startswith(("KMP_", "OMP_"))}
    environment.update(ROW_BOT_DATA_DIR=str(data), ROW_BOT_INSTALL_COUNT="0",
                       PYTHONPATH=os.pathsep.join([str(root / "src"), str(root)]))
    done = subprocess.run([sys.executable, "-c", textwrap.dedent(BOTH_IN_ONE_PROCESS), order], env=environment,
                          cwd=root, capture_output=True, text=True, timeout=180)
    assert done.returncode == 0 and "both work" in done.stdout, done.stderr[-3000:]
