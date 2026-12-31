"""The local search model computes in float32 where its saved format is slow (U169): the same vectors as the whole model
in float32, nothing kept, and nothing an index would have to be made again for. Small models with made-up weights."""
from __future__ import annotations

import logging

import pytest

from row_bot import embedding_providers as owner
from row_bot import search_model_format
from row_bot.embedding_config import DEFAULT_CONFIG
from tests.subsystem.knowledge_graph.test_lookups_before_reading import offered_model, words

pytestmark = pytest.mark.subsystem

SAVED = {"mxbai-large-v1": "float16", "qwen3-0.6b": "bfloat16"}


def processor(monkeypatch, *able, onednn=True, architecture="x86_64"):
    import torch

    monkeypatch.setattr(torch.cpu, "get_capabilities", lambda: {**dict.fromkeys(able, True),
                                                                "architecture": architecture})
    monkeypatch.setattr(torch.backends.mkldnn, "is_available", lambda: onednn)


def load(monkeypatch, folder, key, **settings):
    monkeypatch.setattr(owner, "_require_cached_snapshot", lambda _key: folder)
    search = owner._build_local_provider({**DEFAULT_CONFIG, "local_model": key, **settings})
    return getattr(search, "inner", search) if isinstance(search, owner._DimensionAdapter) else search


@pytest.mark.parametrize("key", SAVED)
def test_vectors_are_float32s_the_weights_stay_as_saved_and_an_earlier_index_still_answers(monkeypatch, tmp_path, key):
    import numpy
    import torch

    offered_model(tmp_path, key)
    texts = [words(number, 6 + 5 * number) for number in range(12)]
    asked = [words(number, 9) for number in range(30, 36)]
    processor(monkeypatch, "avx512_fp16", "avx512_bf16")
    before = load(monkeypatch, tmp_path, key)
    whole = load(monkeypatch, tmp_path, key)
    whole.inner._client.to(torch.float32)
    processor(monkeypatch)
    now = load(monkeypatch, tmp_path, key)
    weights = {name: value.clone() for name, value in now.inner._client.state_dict().items()}

    vectors = now.embed_documents(texts)
    questions = [now.embed_query(text) for text in asked]

    assert vectors == whole.embed_documents(texts)
    assert questions == [whole.embed_query(text) for text in asked]
    index = before.embed_documents(texts)
    assert index != vectors
    after = now.inner._client.state_dict()
    assert {str(value.dtype) for value in after.values() if value.is_floating_point()} == {f"torch.{SAVED[key]}"}
    assert after.keys() == weights.keys() and all(torch.equal(after[name], weights[name]) for name in weights)

    def scores(looked_up):
        some, others = (numpy.array(each) / numpy.linalg.norm(each, axis=1, keepdims=True)
                        for each in (looked_up, index))
        return some @ others.T

    # An index made before: scores change by rounding only (this model has 32 numbers a vector), and each text finds
    # itself first.
    assert numpy.allclose(scores(questions), scores([before.embed_query(text) for text in asked]), atol=0.02, rtol=0)
    assert scores([now.embed_query(text) for text in texts]).argmax(axis=1).tolist() == list(range(len(texts)))


@pytest.mark.parametrize(("saved", "able", "onednn", "computes"), [
    ("float16", (), True, "float32"),
    ("float16", ("avx512_bf16",), True, "float32"),
    ("float16", ("fp16_arith", "bf16"), True, "float32"),
    ("float16", ("avx512_bf16", "avx512_fp16"), True, "float16"),
    ("float16", ("avx_ne_convert",), True, "float16"),  # Core Ultra 200.
    ("bfloat16", (), True, "float32"),
    ("bfloat16", ("avx_ne_convert",), True, "bfloat16"),
    ("bfloat16", ("avx512_bf16",), True, "bfloat16"),
    ("bfloat16", ("fp16_arith", "bf16"), True, "bfloat16"),
    ("bfloat16", ("fp16_arith", "bf16"), False, "float32"),  # Every Mac.
    ("float32", (), False, "float32"),
])
def test_the_saved_format_stays_only_where_the_processor_is_quick_with_it(monkeypatch, caplog, saved, able, onednn,
                                                                          computes):
    import torch

    processor(monkeypatch, *able, onednn=onednn)
    model = torch.nn.Sequential(torch.nn.Embedding(8, 4), torch.nn.Linear(4, 4), torch.nn.LayerNorm(4)).to(
        getattr(torch, saved))
    with caplog.at_level(logging.INFO, search_model_format.__name__):
        search_model_format.compute_quickly(model, "made-up")

    assert str(model(torch.tensor([1, 2])).dtype) == f"torch.{computes}"
    assert [record.getMessage().split(":")[0] for record in caplog.records] == (
        [] if saved == "float32" else [f"Search model made-up computes in {computes}" + (
            ", as it is saved" if computes == saved else "")])


def test_on_arm_a_short_question_is_as_it_was_and_a_longer_text_is_float32s(monkeypatch, tmp_path):
    offered_model(tmp_path, "qwen3-0.6b")
    before, now, elsewhere = {}, {}, {}
    for found, setting in ((before, {"able": ["avx512_bf16"]}), (now, {"architecture": "arm64", "onednn": False}),
                           (elsewhere, {})):
        setting = dict(setting)
        processor(monkeypatch, *setting.pop("able", ()), **setting)
        search = load(monkeypatch, tmp_path, "qwen3-0.6b")
        found.update({count: search.embed_query(words(5, count)) for count in (4, 31, 32, 90)})
        found["eight"] = search.embed_documents([words(number, 6) for number in range(8)])

    assert before != elsewhere and all(before[some] != elsewhere[some] for some in before)
    assert now == {4: before[4], 31: before[31], 32: elsewhere[32], 90: elsewhere[90], "eight": elsewhere["eight"]}


def test_a_model_with_a_layer_it_does_not_know_stays_as_it_is_saved(monkeypatch, caplog):
    import torch

    processor(monkeypatch)
    model = torch.nn.Sequential(torch.nn.Linear(4, 4), torch.nn.Conv1d(4, 4, 1)).to(torch.float16)
    with caplog.at_level(logging.INFO, search_model_format.__name__):
        search_model_format.compute_quickly(model, "made-up")

    assert model(torch.ones(4, 4, dtype=torch.float16)).dtype == torch.float16
    assert "Conv1d" in caplog.text


def test_a_search_model_starts_as_it_is_saved_when_the_processor_gives_no_answer(monkeypatch, tmp_path):
    import torch

    offered_model(tmp_path, "mxbai-large-v1", layers=1)
    processor(monkeypatch, "avx512_fp16")
    expected = load(monkeypatch, tmp_path, "mxbai-large-v1").embed_query(words(1, 5))
    monkeypatch.setattr(torch.cpu, "get_capabilities", lambda: {}["no answer"])

    assert load(monkeypatch, tmp_path, "mxbai-large-v1").embed_query(words(1, 5)) == expected


@pytest.mark.parametrize(("stored", "together"), [(32, 8), (4, 4), (100, 100)])
def test_eight_texts_are_read_together_unless_the_person_set_a_number(monkeypatch, tmp_path, stored, together):
    offered_model(tmp_path, "mxbai-large-v1", layers=1)
    search = load(monkeypatch, tmp_path, "mxbai-large-v1", batch_size=stored)
    sizes = []
    vocabulary = next(part for part in search.inner._client.modules() if getattr(part, "num_embeddings", 0) == 100)
    vocabulary.register_forward_pre_hook(lambda _part, given: sizes.append(len(given[0])))
    search.embed_documents([words(number, 5) for number in range(120)])
    assert max(sizes) == together and sum(sizes) == 120
