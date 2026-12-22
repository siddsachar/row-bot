"""What 5.5.1 left on disk for memory and document search, and an embedding that answers as the one it was made with.

``search_5_5_1.zip`` was made by 5.5.1's own code with faiss-cpu 1.14.3 and LangChain's FAISS store: a profile's
memories (a complete index, then single saves, a change, two removals and one of them saved again), its documents (one
removed and added again) with the older single index and its pickle, bare index files of both metrics (full, empty, and
after removals), and what 5.5.1 answered to each search (``expected.json``).
"""
from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

from langchain_core.embeddings import Embeddings

MODEL = {"version": 1, "provider": "fake", "model": "fixture", "dimension": 8, "normalize": True}


class FixtureEmbeddings(Embeddings):
    def __init__(self):
        self.embedded: list[str] = []

    def embed_query(self, text):
        return [(byte - 127.5) / 127.5 for byte in hashlib.sha256(text.encode()).digest()[:8]]

    def embed_documents(self, texts):
        self.embedded.extend(texts)
        return [self.embed_query(text) for text in texts]


def unpack(folder: Path) -> Path:
    """The profile 5.5.1 left, in *folder*."""
    with zipfile.ZipFile(Path(__file__).with_suffix(".zip")) as archive:
        archive.extractall(folder)
    return folder
