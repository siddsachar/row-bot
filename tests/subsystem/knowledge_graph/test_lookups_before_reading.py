"""A person's look-up goes before the documents being read (U128): between two pieces of the portion the local search
model works on, without changing its vectors. No clock: each portion waits here until the look-up has been asked."""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from row_bot import embedding_providers as owner
from row_bot import memory_policy, torch_threads
from row_bot.embedding_config import LOCAL_MODELS
from tests.subsystem.knowledge_graph.test_knowledge_projection_recovery import add, projection_stack  # noqa: F401

pytestmark = pytest.mark.subsystem

LONG = 10


class Model:
    """Reads a portion in three pieces, and lets look-ups in between them, as the layers of the real one do."""

    def __init__(self):
        self.done, self.started, self.asked = [], threading.Event(), threading.Event()

    def embed_documents(self, texts):
        self.started.set()
        assert self.asked.wait(LONG)
        for piece in range(3):
            owner._LOCAL_EMBEDDING_EXECUTOR.let_lookups_in()
            self.done.append(f"{texts[0]} {piece}")
        return [[float(len(text)), 0.0, 1.0] for text in texts]

    def embed_query(self, text):
        self.done.append(text)
        if text == "fails":
            raise ValueError("no such question")
        return [1.0, 0.0, 0.0]


@pytest.fixture
def lane(monkeypatch):
    """A search model of its own, whose queue tells when something came."""
    lane, model = owner._LocalEmbeddingLane(), Model()
    monkeypatch.setattr(owner, "_LOCAL_EMBEDDING_EXECUTOR", lane)
    yield SimpleNamespace(lane=lane, model=model, search=owner._SerializedLocalEmbeddings(model))
    model.asked.set()


def reads(search, *names):
    """Start reading portions one after another; gives the threads and what each got."""
    found, threads = {}, []
    for name in names:
        texts = [name] * 32
        threads.append(threading.Thread(target=lambda name=name, texts=texts: found.update(
            {name: search.embed_documents(texts)}), daemon=True))
    return threads, found


def queued(lane, count):
    """Wait until *count* calls wait for the thread; each ``submit`` holds the same lock."""
    for _ in range(LONG * 1000):
        with lane._came:
            if len(lane._lookups) + len(lane._calls) == count:
                return
        threading.Event().wait(0.001)
    raise AssertionError("never queued")


def test_a_look_up_goes_into_the_portion_being_read_and_before_the_next(lane):
    threads, found = reads(lane.search, "book", "next")
    threads[0].start()
    assert lane.model.started.wait(LONG)
    threads[1].start()
    queued(lane.lane, 1)
    asking = threading.Thread(target=lambda: found.update(answer=lane.search.embed_query("where is it")), daemon=True)
    asking.start()
    queued(lane.lane, 2)
    lane.model.asked.set()
    for thread in (*threads, asking):
        thread.join(LONG)

    assert lane.model.done == ["where is it", "book 0", "book 1", "book 2", "next 0", "next 1", "next 2"]
    assert found["answer"] == [1.0, 0.0, 0.0] and len(found["book"]) == len(found["next"]) == 32


def test_a_memory_being_saved_goes_first_and_the_document_workers_own_look_ups_dont(lane):
    threads, found = reads(lane.search, "book")
    threads[0].start()
    assert lane.model.started.wait(LONG)
    worker = owner._CapturedEmbeddings(lane.search, lambda: None)
    own = threading.Thread(target=lambda: worker.embed_query("the worker's"), daemon=True)
    own.start()
    queued(lane.lane, 1)
    saving = threading.Thread(target=lambda: lane.search.embed_documents(["a memory"]), daemon=True)
    saving.start()
    queued(lane.lane, 2)
    lane.model.asked.set()
    for thread in (*threads, own, saving):
        thread.join(LONG)

    # It isn't stopped itself for what waits: one piece of work is let in at a time.
    assert lane.model.done == ["a memory 0", "a memory 1", "a memory 2", "book 0", "book 1", "book 2", "the worker's"]


def test_a_look_up_that_fails_leaves_the_portion_alone(lane):
    threads, found = reads(lane.search, "book")
    threads[0].start()
    assert lane.model.started.wait(LONG)
    failed = []

    def ask():
        try:
            lane.search.embed_query("fails")
        except ValueError as error:
            failed.append(str(error))

    asking = threading.Thread(target=ask, daemon=True)
    asking.start()
    queued(lane.lane, 1)
    lane.model.asked.set()
    threads[0].join(LONG)
    asking.join(LONG)
    assert failed == ["no such question"] and len(found["book"]) == 32
    assert lane.search.embed_query("afterwards") == [1.0, 0.0, 0.0]


def test_a_look_up_with_a_limit_gives_up_and_isnt_done_later(lane):
    threads, found = reads(lane.search, "book")
    threads[0].start()
    assert lane.model.started.wait(LONG)
    with owner.lookups_within(0.01), pytest.raises(owner.LocalEmbeddingUnavailable) as busy:
        lane.search.embed_query("too late")
    lane.model.asked.set()
    threads[0].join(LONG)

    assert busy.value.code == "local_model_busy" and len(found["book"]) == 32
    assert lane.search.embed_query("in time") == [1.0, 0.0, 0.0] and "too late" not in lane.model.done


def test_the_real_layers_let_look_ups_in_and_the_vectors_stay_the_same(monkeypatch):
    torch_threads.start()
    torch = pytest.importorskip("torch")
    lane = owner._LocalEmbeddingLane()
    monkeypatch.setattr(owner, "_LOCAL_EMBEDDING_EXECUTOR", lane)
    ran, waiting = [], []

    class Layered(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.other = torch.nn.ModuleList([torch.nn.Identity()])
            self.layers = torch.nn.ModuleList([torch.nn.Linear(8, 8) for _ in range(4)])

        def forward(self, x, ask_at=None):
            question = x[:1]
            for number, layer in enumerate(self.layers):
                if number == ask_at:
                    waiting.append(lane.submit(lambda: (ran.append(number), self(question))[1], first=True))
                x = torch.tanh(layer(x))
                ran.append(f"layer {number}") if ask_at is not None else None
            return x

    model, texts = Layered().eval(), torch.rand(32, 8)
    with torch.inference_mode():
        alone, one = model(texts), model(texts[:1])
        owner._let_lookups_in(model)
        together = lane.submit(torch.inference_mode()(lambda: model(texts, ask_at=2))).result(LONG)
    assert torch.equal(together, alone) and torch.equal(waiting[0].result(LONG), one)
    assert ran == ["layer 0", "layer 1", 2, "layer 2", "layer 3"]


def offered_model(folder, key, *, layers=3, size=32, heads=4, inner=64):
    """The search model *key* as Download leaves it, small and with made-up weights: its architecture, number format
    and pooling are the real one's, from its published settings."""
    import json

    torch_threads.start()
    import torch
    from tokenizers import Tokenizer, models, pre_tokenizers
    from transformers import BertConfig, BertModel, NomicBertConfig, NomicBertModel, PreTrainedTokenizerFast
    from transformers import Qwen3Config, Qwen3Model

    words = {word: number for number, word in enumerate(["[PAD]", "[UNK]", *(f"w{n}" for n in range(98))])}
    common = {"vocab_size": len(words), "hidden_size": size, "num_hidden_layers": layers, "num_attention_heads": heads,
              "intermediate_size": inner, "pad_token_id": 0}
    torch.manual_seed(128)
    model, pooling = {
        "mxbai-large-v1": lambda: (BertModel(BertConfig(**common, max_position_embeddings=512)).to(torch.float16),
                                   "cls_token"),
        "nomic-v1.5": lambda: (NomicBertModel(NomicBertConfig(**common, head_dim=size // heads)), "mean_tokens"),
        "qwen3-0.6b": lambda: (Qwen3Model(Qwen3Config(**common, num_key_value_heads=heads // 2, use_cache=True,
                                                      head_dim=2 * size // heads)).to(torch.bfloat16), "lasttoken"),
    }[key]()
    model.save_pretrained(folder)
    tokenizer = Tokenizer(models.WordLevel(words, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = pre_tokenizers.WhitespaceSplit()
    PreTrainedTokenizerFast(tokenizer_object=tokenizer, pad_token="[PAD]", unk_token="[UNK]",
                            model_max_length=512).save_pretrained(folder)
    parts = ["Transformer", "Pooling", *(["Normalize"] if key == "qwen3-0.6b" else [])]
    (folder / "modules.json").write_text(json.dumps([
        {"idx": number, "name": str(number), "path": f"{number}_{part}" if number else "",
         "type": f"sentence_transformers.models.{part}"} for number, part in enumerate(parts)]), encoding="utf-8")
    (folder / "1_Pooling").mkdir()
    (folder / "1_Pooling" / "config.json").write_text(json.dumps(
        {"word_embedding_dimension": size, f"pooling_mode_{pooling}": True,
         "pooling_mode_mean_tokens": pooling == "mean_tokens"}), encoding="utf-8")


def words(start, count):
    return " ".join(f"w{(start * 7 + number * (start % 5 + 1)) % 98}" for number in range(count))


@pytest.mark.parametrize("computer", ["quick with the saved format", "x86_64", "arm64"])
@pytest.mark.parametrize("key", LOCAL_MODELS)
def test_look_ups_between_every_layer_change_no_vector_of_any_model_offered(monkeypatch, tmp_path, key,
                                                                                    computer):
    """The model runs again inside its own run, so nothing it keeps on itself may leak from one into the other: with
    shorter and longer texts than the portion's, asked before each of its layers. The same whether the processor is
    quick with the format the weights are saved in, or the model computes in float32, or in float32 all but the short
    look-ups (U169)."""
    import torch

    monkeypatch.setattr(torch.cpu, "get_capabilities", lambda: {
        "avx512_fp16": computer.startswith("quick"), "avx512_bf16": computer.startswith("quick"),
        "architecture": computer})
    monkeypatch.setattr(torch.backends.mkldnn, "is_available", lambda: True)
    offered_model(tmp_path, key)
    asked, layers = [], []

    class Asking(owner._LocalEmbeddingLane):
        def let_lookups_in(self):
            if not self._letting_in:
                layers.append(threading.current_thread().name)
                for method, value in lookups if asking else ():
                    asked.append(self.submit(getattr(search.inner, method), value, first=True))
            super().let_lookups_in()

    monkeypatch.setattr(owner, "_LOCAL_EMBEDDING_EXECUTOR", Asking())
    monkeypatch.setattr(owner, "_require_cached_snapshot", lambda _key: tmp_path)
    search = owner._build_local_provider({"provider": "local", "local_model": key, "dimension": None, "batch_size": 4})
    search = getattr(search, "inner", search) if isinstance(search, owner._DimensionAdapter) else search
    portion = [words(number, 20 + 9 * number) for number in range(8)]
    lookups = [("embed_query", words(50, 3)), ("embed_query", words(51, 300)),
               ("embed_documents", [words(52, 5), words(53, 200)])]
    asking = False
    alone = search.embed_documents(portion)
    expected = [getattr(search, method)(value) for method, value in lookups]
    assert len({tuple(vector) for vector in alone}) == len(portion)

    layers.clear()
    asking = True
    together = search.embed_documents(portion)
    asking = False

    assert len(layers) == 2 * 3 and len(asked) == len(layers) * len(lookups)  # Two runs of four texts, three layers.
    assert together == alone
    assert [future.result(LONG) for future in asked] == expected * len(layers)
    assert search.embed_documents(portion) == alone


def test_an_answer_goes_on_by_the_words_and_says_so_when_the_model_stays_busy(projection_stack, lane, monkeypatch):  # noqa: F811
    kg, *_ = projection_stack
    add(kg)
    kg.rebuild_index()
    monkeypatch.setattr(owner, "ANSWER_LOOKUP_SECONDS", 0.01)
    monkeypatch.setattr(kg, "_get_embedding_model", lambda **_kw: lane.search)
    threads, _found = reads(lane.search, "book")
    threads[0].start()
    assert lane.model.started.wait(LONG)
    name = kg.list_entities()[0]["subject"]
    seen = []
    retrieve = kg.retrieve_memory_candidates
    monkeypatch.setattr(kg, "retrieve_memory_candidates",
                        lambda *args, **kw: (seen.append(memory_policy.is_recalling("reply-1")), retrieve(*args, **kw))[1])

    decision = memory_policy.build_auto_recall(f"What do you remember about {name}?", [], generation_id="reply-1")

    assert decision.trace["semantic_fallback_code"] == "local_model_busy" and decision.candidates_seen >= 1
    notice, = memory_policy.consume_recall_fallback_notices("reply-1")
    assert notice["message"] == "Row-Bot matched your memories by their words, not their meaning, and continued."
    assert notice["action"] == "It may be reading documents. It works again by itself."
    assert seen == [True] and not memory_policy.is_recalling("reply-1")
