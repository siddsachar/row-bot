"""Memory and document indexes 5.5.1 wrote keep working, with nothing embedded again."""
from __future__ import annotations

import json
import tracemalloc
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from langchain_core.documents import Document

from row_bot.flat_vector_storage import FlatVectors, decode_flat_vectors, nearest, write_flat_vectors
from tests.fixtures.search_5_5_1 import MODEL, FixtureEmbeddings, unpack

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.fixture
def profile(tmp_path):
    data = unpack(tmp_path / "data")
    return data, json.loads((data / "expected.json").read_text(encoding="utf-8"))


@pytest.fixture
def memories(profile, monkeypatch, reload_for_data_dir):
    from row_bot import embedding_config, wiki_vault

    data, expected = profile
    (kg,) = reload_for_data_dir(data, "row_bot.knowledge_graph")
    embedding = FixtureEmbeddings()
    monkeypatch.setattr(embedding_config, "get_embedding_config", lambda: {"batch_size": 32})
    monkeypatch.setattr(embedding_config, "active_embedding_metadata", lambda *_a, **_kw: dict(MODEL))
    monkeypatch.setattr(kg, "_get_embedding_model", lambda **_kw: embedding)
    monkeypatch.setattr(wiki_vault, "is_enabled", lambda: False)
    return kg, embedding, expected


@pytest.fixture
def documents(profile, monkeypatch, reload_for_data_dir):
    data, expected = profile
    (index,) = reload_for_data_dir(data, "row_bot.document_index")
    embedding = FixtureEmbeddings()
    monkeypatch.setattr(index, "active_embedding_metadata", lambda *_a: dict(MODEL))
    facade = index.DocumentVectorStoreFacade(embedding_factory=lambda: embedding)
    return index, facade, embedding, expected


def _ids(kg, query="tea"):
    return {entity["subject"]: entity["id"] for entity in kg.semantic_search(query, top_k=50, threshold=-1)}


def test_memories_are_found_as_before(memories):
    kg, embedding, expected = memories
    answers = [[[entity["subject"], entity["score"]] for entity in kg.semantic_search(query, top_k=k, threshold=-1)]
               for query in expected["queries"] for k in (3, 50)]
    for found, before in zip(answers, expected["memories"], strict=True):
        assert [subject for subject, _score in found] == [subject for subject, _score in before]
        assert [score for _subject, score in found] == pytest.approx([score for _subject, score in before], abs=2e-4)
    assert embedding.embedded == []


def test_old_memories_change_go_and_come_back_embedding_only_what_changed(memories, reload_for_data_dir):
    kg, embedding, _expected = memories
    before = _ids(kg)
    added = kg.save_entity("fact", "The kettle", "Is in the left cupboard.", source="test")
    kg.delete_entity(before["Fact 1"])
    kg.update_entity(before["Fact 2"], "Changed in 5.5.2.")
    kg.save_entity("fact", "Fact 1", "Synthetic memory number 1.", source="test")
    assert sorted(embedding.embedded) == sorted([
        "fact | The kettle | Is in the left cupboard.", "fact | Fact 2 | Changed in 5.5.2.",
        "fact | Fact 1 | Synthetic memory number 1."])
    assert kg.memory_vector_status()["ready"]
    after = _ids(kg)
    assert set(after) == {*before, "The kettle"}
    assert kg.semantic_search("fact | The kettle | Is in the left cupboard.", top_k=1)[0]["id"] == added["id"]
    # A complete rebuild reuses every vector, the old files' included.
    embedding.embedded.clear()
    kg.save_entity("fact", "One more", "To rebuild for.", source="test")
    embedding.embedded.clear()
    kg.rebuild_index()
    assert embedding.embedded == []
    assert set(_ids(kg)) == {*after, "One more"}


def test_a_damaged_old_index_is_reported_and_rebuilt_from_the_saved_memories(memories):
    kg, embedding, _expected = memories
    names = set(_ids(kg))
    selected, directory = kg._load_vector_generation(kg._projection_state())
    segment = kg._VECTOR_DIR / "generations" / selected["base"]["generation"] / "segment-000000.faiss"
    segment.write_bytes(segment.read_bytes()[:-3])
    assert kg.memory_vector_status()["state"] == "failed"
    kg.rebuild_index()
    assert kg.memory_vector_status()["ready"] and set(_ids(kg)) == names
    assert embedding.embedded and all("Fact" in text for text in embedding.embedded)


def test_documents_and_the_older_single_index_are_found_as_before(documents):
    _index, facade, embedding, expected = documents
    answers = [[[chunk.page_content, chunk.metadata["source"], score]
                for chunk, score in facade.similarity_search_with_score(query, k=k)]
               for query in expected["queries"] for k in (3, 50)]
    for found, before in zip(answers, expected["documents"], strict=True):
        assert [item[:2] for item in found] == [item[:2] for item in before]
        assert [item[2] for item in found] == pytest.approx([item[2] for item in before], rel=1e-5)
    assert embedding.embedded == []


def test_documents_are_added_and_removed_beside_old_ones(documents, tmp_path):
    index, facade, embedding, _expected = documents

    def sources():
        return {chunk.metadata["source"] for chunk in facade.similarity_search("tea", k=50)}

    chunks = [Document(page_content=f"recipe part {number}", metadata={"chunk_index": number}) for number in range(5)]
    manifest = index.build_unpublished_document(
        document_id="recipe", original_name="recipe.txt", stored_name="recipe.txt", content_sha256="b" * 64,
        chunks=chunks, work_document_dir=tmp_path / "work", embedding=embedding, embedding_metadata=MODEL,
        segment_chunks=4)
    assert sources() == {"garden.txt", "invoice.txt", "old.txt"}, "not there before it is published"
    index.publish_document(tmp_path / "work", manifest)
    assert sources() == {"garden.txt", "invoice.txt", "old.txt", "recipe.txt"}
    assert facade.similarity_search_with_score("recipe part 3", k=1)[0][0].page_content == "recipe part 3"
    index.remove_document_shard("garden")
    assert sources() == {"invoice.txt", "old.txt", "recipe.txt"}
    assert embedding.embedded == [chunk.page_content for chunk in chunks]


def test_a_search_takes_about_as_much_memory_as_its_files(memories, documents):
    """Each small file was read into 256 MB, for tens of milliseconds a file."""
    kg, _embedding, _expected = memories
    _index, facade, _documents_embedding, _ = documents
    kg.semantic_search("tea", top_k=3, threshold=-1)
    facade.similarity_search("tea", k=3)
    for search in (lambda: kg.semantic_search("tea", top_k=3, threshold=-1), lambda: facade.similarity_search("tea", k=3)):
        tracemalloc.start()
        try:
            assert search()
            assert tracemalloc.get_traced_memory()[1] < 16_000_000
        finally:
            tracemalloc.stop()


@pytest.mark.parametrize("metric", ["l2", "inner_product"])
@pytest.mark.parametrize("state", ["", "-changed"])
def test_both_metrics_find_the_same_rows_and_write_the_same_file(profile, tmp_path, metric, state):
    data, expected = profile
    path = data / "bare" / f"{metric}{state}.faiss"
    vectors = decode_flat_vectors(path.read_bytes(), expected_metric=metric)
    found = nearest(vectors, np.array(expected["bare"]["query"], dtype=np.float32), 12)
    scores, rows = expected["bare"][metric + state]
    assert [score for _row, score in found] == pytest.approx(scores, rel=1e-5)
    # Rows 2, 7 and 21 are the same: FAISS gave them in any order, Row-Bot the earliest first.
    same = {1, 6, 19} if state else {2, 7, 21}
    assert [row for row, _score in found[:3]] == sorted(same)
    assert set(rows[:3]) == same and [row for row, _score in found[3:]] == rows[3:]
    write_flat_vectors(tmp_path / "again.faiss", vectors.vectors, metric)
    assert (tmp_path / "again.faiss").read_bytes() == path.read_bytes()


@pytest.mark.parametrize("metric", ["l2", "inner_product"])
def test_an_empty_index_is_read_searched_and_written(profile, tmp_path, metric):
    data, _expected = profile
    path = data / "bare" / f"{metric}-empty.faiss"
    vectors = decode_flat_vectors(path.read_bytes())
    assert vectors.count == 0 and nearest(vectors, np.ones(8, dtype=np.float32), 5) == []
    write_flat_vectors(tmp_path / "again.faiss", vectors.vectors, metric)
    assert (tmp_path / "again.faiss").read_bytes() == path.read_bytes()


def test_a_file_is_never_written_over_another(tmp_path):
    rows = np.ones((2, 3), dtype=np.float32)
    write_flat_vectors(tmp_path / "a.faiss", rows, "l2")
    before = (tmp_path / "a.faiss").read_bytes()
    with pytest.raises(FileExistsError):
        write_flat_vectors(tmp_path / "a.faiss", rows * 2, "l2")
    assert (tmp_path / "a.faiss").read_bytes() == before


def test_of_equal_scores_the_earlier_row_wins_also_when_not_all_fit():
    rows = np.tile(np.array([[0.6, 0.8], [1.0, 0.0]], dtype=np.float32), (50, 1))
    for metric in ("inner_product", "l2"):
        found = nearest(FlatVectors(2, 100, metric, rows), np.array([1.0, 0.0], dtype=np.float32), 4)
        assert [row for row, _score in found] == [1, 3, 5, 7]


def test_a_save_that_overtakes_a_searchs_rebuild_is_no_failure(memories, monkeypatch):
    """The index was marked as failed, and Settings and Monitor said so until something was saved again."""
    from row_bot.application.settings_snapshot import memory_index_status

    kg, embedding, _expected = memories
    with monkeypatch.context() as patched:
        patched.setattr(kg, "_upsert_index", lambda _entity: None)
        waiting = kg.save_entity("fact", "Waiting", "Not in the index yet.", source="test")
        embed = embedding.embed_documents

        def overtaken(texts):
            kg.update_entity(waiting["id"], "Changed while the index was built.")
            return embed(texts)

        patched.setattr(embedding, "embed_documents", overtaken)
        with pytest.raises(kg.MemorySemanticUnavailable, match="still adding"):
            kg.semantic_search("tea")
    assert memory_index_status(kg._VECTOR_DIR.parent / "memory.db")["state"] == "pending"
    assert "Waiting" in _ids(kg)


def test_a_search_during_saves_sees_a_whole_index_or_says_it_is_still_being_built(memories):
    kg, _embedding, _expected = memories
    old = set(_ids(kg))

    def search():
        try:
            return set(_ids(kg))
        except kg.MemorySemanticUnavailable as reason:
            assert "still adding" in str(reason)
            return old

    def save():
        for number in range(5):
            kg.save_entity("fact", f"New {number}", "Saved while searching.", source="test")

    with ThreadPoolExecutor(max_workers=4) as pool:
        saving = pool.submit(save)
        searches = []
        while not saving.done():
            searches += [pool.submit(search) for _ in range(2)]
            searches[-1].result(timeout=60)
        saving.result()
        found = [each.result(timeout=60) for each in searches]
    assert found and all(old <= names for names in found)
    assert set(_ids(kg)) == old | {f"New {number}" for number in range(5)}
