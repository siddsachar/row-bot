"""Memory search with a made-up search model, and the ways taking a deleted memory out of it can fail."""
from __future__ import annotations

from contextlib import closing
import errno
import sqlite3

#: Another change overtakes every try, the disk is full, or another search model was chosen and Rebuild not pressed.
CAUSES = ("overtaken", "disk full", "another model")
TOPICS = ("boat", "tea", "music")


class Embedding:
    """A text is near another about the same things."""

    def _vector(self, text: str) -> list[float]:
        words = text.lower().replace("sail", "boat").replace("brew", "tea")
        return [float(topic in words) for topic in TOPICS] + [0.1]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


class Search:
    """Search as the app has it, on *kg*: ``stop`` keeps deleted memories in it until ``go_on``."""

    def __init__(self, kg, monkeypatch) -> None:
        from row_bot import embedding_config

        self.kg, self._stopped = kg, monkeypatch.context()
        self.model = {"version": 1, "provider": "fake", "model": "one", "dimension": 4, "normalize": True}
        monkeypatch.setattr(embedding_config, "get_embedding_config", lambda: {"provider": "fake", "batch_size": 32})
        monkeypatch.setattr(embedding_config, "active_embedding_metadata", lambda *_a, **_k: dict(self.model))
        monkeypatch.setattr(kg, "_get_embedding_model", lambda **_kw: Embedding())
        monkeypatch.setattr(kg, "_skip_reindex", False)

    def stop(self, cause: str) -> None:
        kg, patched = self.kg, self._stopped.__enter__()
        if cause == "overtaken":
            select, tries = kg._select_vector_generation, []

            def overtaken(*args, **kwargs):
                tries.append(1)
                with closing(sqlite3.connect(kg.DB_PATH)) as conn:
                    conn.execute("UPDATE entities SET tags=? WHERE rowid=(SELECT MIN(rowid) FROM entities)",
                                 (f"edited {len(tries)}",))
                    conn.commit()
                return select(*args, **kwargs)

            patched.setattr(kg, "_select_vector_generation", overtaken)
        elif cause == "disk full":
            def full(*_args, **_kwargs):
                raise OSError(errno.ENOSPC, "No space left on device")

            patched.setattr(kg, "_write_generation_manifest", full)
        else:
            self.model["model"] = "two"

    def go_on(self) -> None:
        self._stopped.__exit__(None, None, None)
        self.model["model"] = "one"
