"""A real Remove, and a real Remove all, start the 30 days of what they keep (5.6)."""
# ruff: noqa: F811 -- the shared library fixture.
from pathlib import Path

import pytest

from row_bot import kept_copies, removed_copies, storage_areas
from tests.subsystem.knowledge_graph.test_document_removal import document, stack  # noqa: F401

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def _expire(monkeypatch, days: float) -> None:
    now = kept_copies.now() + days * 86400
    with monkeypatch.context() as patch:
        patch.setattr(kept_copies, "now", lambda: now)
        for record in list(kept_copies.folder(kept_copies.DOCUMENT_REMOVALS).iterdir()):
            if kept_copies._due(record, now):
                kept_copies.remove(record)
        removed_copies.sweep()


def _sources(result) -> list[Path]:
    return [Path(row["path"]) for row in result["retained_copies"] if row["kind"] == "document_source"]


def test_remove_dates_its_copy_and_only_that_document_goes(stack, monkeypatch):
    doc, stays = document(stack, "Lease.txt"), document(stack, "Recipes.txt")
    result = stack["docs"].remove_document_details(doc["job"].id)
    assert result["status"] == "complete", result["failures"]
    (source,) = _sources(result)
    (copy,) = removed_copies.kept()
    # The removal leaves the file under two names: it is one file, and counts once. So does the vault's copy.
    assert len(list(source.parent.iterdir())) == 2
    assert (copy.copy_id, copy.words, copy.size) == (result["removal_id"], "Lease.txt", 2 * len(doc["content"]))
    assert storage_areas.size_of(removed_copies.places(), []) == 2 * len(doc["content"])

    _expire(monkeypatch, 29.9)
    assert source.read_bytes() == doc["content"]
    _expire(monkeypatch, 30.1)
    assert not source.exists() and removed_copies.kept() == []
    # The one still in the library keeps its source, its place in search and its vault copy.
    saved = next(row for row in stack["service"].list_document_records() if row["document_id"] == stays["job"].id)
    assert stack["service"]._saved_source(saved["staged_path"]).read_bytes() == stays["content"]
    assert stays["live"].is_dir() and stays["raw"].is_file()
    # Asking again about a removal that finished still answers, with its copy gone.
    assert stack["docs"].remove_document_details(doc["job"].id)["status"] == "complete"


def test_remove_all_dates_every_copy_and_the_earlier_index(stack, monkeypatch):
    docs = stack["docs"]
    for name in ("One.txt", "Two.txt"):
        document(stack, name)
    docs.VECTOR_STORE_DIR.mkdir()
    (docs.VECTOR_STORE_DIR / "data").write_bytes(b"An index from before 4.6.0")
    result = docs.clear_documents_details()
    assert result["status"] == "complete", result["failures"]
    assert sorted(copy.words for copy in removed_copies.kept()) == [
        "Earlier search index", "One.txt", "Two.txt"]
    index = docs.VECTOR_STORE_DIR.with_name(f"{docs.VECTOR_STORE_DIR.name}.retired-{result['removal_id']}")
    assert (index / "data").is_file()
    _expire(monkeypatch, 30.1)
    assert not index.exists() and not any(path.exists() for path in _sources(result))
    assert removed_copies.kept() == []


def test_a_removal_held_up_starts_its_30_days_when_it_is_finished(stack, monkeypatch):
    doc, docs = document(stack), stack["docs"]
    with monkeypatch.context() as patch:
        patch.setattr(docs, "_retire_raw_copy", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("held")))
        assert docs.remove_document_details(doc["job"].id)["status"] == "partial"
    removed_copies.sweep()
    assert removed_copies.kept() == []
    assert docs.remove_document_details(doc["job"].id)["status"] == "complete"
    assert len(removed_copies.kept()) == 1
