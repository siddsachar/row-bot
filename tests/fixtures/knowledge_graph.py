from __future__ import annotations

from pathlib import Path
from typing import Any


def fresh_knowledge_graph(tmp_path: Path, monkeypatch, reload_for_data_dir):
    (kg,) = reload_for_data_dir(tmp_path / "row-bot-data", "row_bot.knowledge_graph")
    kg._skip_reindex = True
    monkeypatch.setattr(kg, "semantic_search", lambda *_args, **_kwargs: [])
    kg._get_conn().close()  # set up on first use, as the app's start-up does (the import opens nothing)
    return kg


def entity_payload(subject: str, entity_type: str = "person", **properties: Any) -> dict[str, Any]:
    return {
        "subject": subject,
        "entity_type": entity_type,
        "description": properties.pop("description", f"{subject} fixture entity"),
        "source": properties.pop("source", "test"),
        "properties": properties,
    }
