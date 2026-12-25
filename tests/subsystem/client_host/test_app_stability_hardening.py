from types import SimpleNamespace

import pytest


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    path = tmp_path / "data"
    path.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(path))
    yield path


def test_provider_qualified_cloud_defaults_validate_after_refresh(monkeypatch):
    import row_bot.models as models
    import row_bot.providers.codex as codex

    with models._cloud_cache_lock:
        models._cloud_model_cache.clear()
        models._cloud_model_cache["gpt-4.1"] = {"provider": "openai"}

    assert models._cloud_model_available_after_refresh("model:openai:gpt-4.1")

    monkeypatch.setattr(
        codex,
        "list_codex_model_infos",
        lambda: [SimpleNamespace(model_id="gpt-5.5")],
    )

    assert models._cloud_model_available_after_refresh("model:codex:gpt-5.5")
    assert not models._cloud_model_available_after_refresh("model:codex:not-present")


def test_stability_suppresses_benign_windows_proactor_reset():
    import row_bot.stability as stability

    context = {
        "handle": "<Handle _ProactorBasePipeTransport._call_connection_lost()>",
    }
    benign = ConnectionResetError(
        10054,
        "An existing connection was forcibly closed by the remote host",
    )

    assert stability._is_benign_asyncio_connection_reset(
        "Exception in callback _ProactorBasePipeTransport._call_connection_lost()",
        benign,
        context,
    )
    assert not stability._is_benign_asyncio_connection_reset(
        "Exception in callback something_else()",
        ValueError("boom"),
        {},
    )


def test_chats_started_at_once_on_a_new_database_all_set_it_up(data_dir, monkeypatch, reload_for_data_dir):
    """Two connections setting up a new threads.db at once each found the columns missing, and the
    second ALTER failed ("duplicate column name"), so that chat could not start."""
    import sqlite3
    import threading
    from contextlib import closing

    (threads,) = reload_for_data_dir(data_dir, "row_bot.threads")
    monkeypatch.setattr(threads, "DB_PATH", str(data_dir / "fresh-threads.db"))
    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")  # as the checkpointer leaves it, before any chat starts
    starting = threading.Barrier(6)
    failures: list[BaseException] = []

    def start(index: int) -> None:
        starting.wait()
        try:
            threads.create_thread(f"Chat {index}", thread_id=f"chat-{index}", seed_default_skills=False)
        except BaseException as exc:
            failures.append(exc)

    workers = [threading.Thread(target=start, args=(index,)) for index in range(6)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=60)

    assert failures == []
    assert {row[0] for row in threads._list_threads()} == {f"chat-{index}" for index in range(6)}


def test_checkpoint_cleanup_keeps_latest_and_prunes_old(data_dir, monkeypatch, reload_for_data_dir):
    import sqlite3

    (threads,) = reload_for_data_dir(data_dir, "row_bot.threads")
    monkeypatch.setattr(threads, "DB_PATH", str(data_dir / "threads.db"))
    threads._init_thread_db(raise_on_error=True)

    with sqlite3.connect(threads.DB_PATH) as conn:
        conn.execute(
            "CREATE TABLE checkpoints (thread_id TEXT, checkpoint_ns TEXT, checkpoint_id TEXT)"
        )
        conn.execute(
            "CREATE TABLE writes (thread_id TEXT, checkpoint_ns TEXT, checkpoint_id TEXT, value TEXT)"
        )
        conn.execute(
            "INSERT INTO thread_meta (thread_id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
            ("old-thread", "Old", "2000-01-01T00:00:00", "2000-01-01T00:00:00"),
        )
        for idx in range(125):  # several of the pruning's batches
            cid = f"cp-{idx}"
            conn.execute("INSERT INTO checkpoints VALUES (?, ?, ?)", ("old-thread", "", cid))
            conn.execute("INSERT INTO writes VALUES (?, ?, ?, ?)", ("old-thread", "", cid, "x"))
        conn.commit()

    stats = threads.cleanup_old_checkpoints(keep_per_thread=2, min_age_minutes=0)

    with sqlite3.connect(threads.DB_PATH) as conn:
        checkpoint_ids = [
            row[0]
            for row in conn.execute(
                "SELECT checkpoint_id FROM checkpoints ORDER BY rowid"
            ).fetchall()
        ]
        write_ids = [
            row[0]
            for row in conn.execute(
                "SELECT checkpoint_id FROM writes ORDER BY rowid"
            ).fetchall()
        ]

    assert stats["checkpoints"] == 123
    assert stats["writes"] == 123
    assert checkpoint_ids == ["cp-123", "cp-124"]
    assert write_ids == ["cp-123", "cp-124"]


@pytest.mark.parametrize("late", [False, True], ids=["in-order", "writes-come-late"])
def test_a_long_run_keeps_only_its_newest_checkpoints_and_still_resumes(
        data_dir, reload_for_data_dir, monkeypatch, late):
    """I32: a workflow chat saves its whole history at every step; old copies go as new ones are saved.

    LangGraph saves a step's writes on other threads: *late* saves each one again once the run has gone on,
    when most of their checkpoints are gone and one waits for the approval."""
    from langgraph.graph import END, START, MessagesState, StateGraph
    from langgraph.types import Command, interrupt

    from langchain_core.messages import AIMessage, HumanMessage

    (threads,) = reload_for_data_dir(data_dir, "row_bot.threads")

    def step(state):
        count = len(state["messages"])
        if count == 6:
            return {"messages": [AIMessage(content=f"approved {interrupt('approve?')}", id=f"step-{count}")]}
        return {"messages": [AIMessage(content="tool output " * 500, id=f"step-{count}")]}

    graph = StateGraph(MessagesState)
    graph.add_node("step", step)
    graph.add_edge(START, "step")
    graph.add_conditional_edges("step", lambda state: END if len(state["messages"]) >= 20 else "step")
    app = graph.compile(checkpointer=threads.checkpointer)
    save_writes, saved = threads.checkpointer.put_writes, []

    def record(*args, **kwargs):
        saved.append((args, kwargs))
        save_writes(*args, **kwargs)

    monkeypatch.setattr(threads.checkpointer, "put_writes", record)

    def save_late():
        for args, kwargs in saved if late else ():
            save_writes(*args, **kwargs)
        saved.clear()

    def counts(thread_id):
        with threads.checkpointer.cursor(transaction=False) as conn:
            kept = conn.execute("SELECT COUNT(*) FROM checkpoints WHERE thread_id = ?", (thread_id,)).fetchone()[0]
            orphan_writes = conn.execute(
                "SELECT COUNT(*) FROM writes w WHERE thread_id = ? AND NOT EXISTS (SELECT 1 FROM checkpoints c "
                "WHERE c.thread_id = w.thread_id AND c.checkpoint_ns = w.checkpoint_ns "
                "AND c.checkpoint_id = w.checkpoint_id)", (thread_id,)).fetchone()[0]
        return kept, orphan_writes

    other = {"configurable": {"thread_id": "other-chat"}}
    app.invoke({"messages": [HumanMessage(content="hi", id="other-ask")]}, {**other, "recursion_limit": 100})
    other_before = counts("other-chat")

    config = {"configurable": {"thread_id": "workflow-chat"}, "recursion_limit": 100}
    app.invoke({"messages": [HumanMessage(content="go", id="ask")]}, config)
    save_late()
    assert app.get_state(config).next == ("step",)  # paused for the approval
    assert counts("workflow-chat") == (threads.CHECKPOINTS_KEPT, 0)

    assert [pending.value for pending in app.get_state(config).interrupts] == ["approve?"]

    app.invoke(Command(resume="yes"), config)
    save_late()
    final = app.get_state(config).values["messages"]
    assert [message.id for message in final] == ["ask", *[f"step-{index}" for index in range(1, 20)]]
    assert final[6].content == "approved yes"
    assert counts("workflow-chat") == (threads.CHECKPOINTS_KEPT, 0)
    assert counts("other-chat") == other_before


def test_a_step_saved_after_its_checkpoint_is_gone_leaves_nothing(data_dir, reload_for_data_dir):
    """LangGraph saves a step's writes on other threads: before or after the step's own checkpoint."""
    from langgraph.checkpoint.base import empty_checkpoint

    (threads,) = reload_for_data_dir(data_dir, "row_bot.threads")

    def config(checkpoint_id):
        return {"configurable": {"thread_id": "chat", "checkpoint_ns": "", "checkpoint_id": checkpoint_id}}

    def save(checkpoint_id):
        threads.checkpointer.put(config(None), {**empty_checkpoint(), "id": checkpoint_id}, {}, {})

    def written(checkpoint_id):
        threads.checkpointer.put_writes(config(checkpoint_id), [("messages", "tool output")], "task")
        with threads.checkpointer.cursor(transaction=False) as conn:
            return [row[0] for row in conn.execute("SELECT checkpoint_id FROM writes ORDER BY checkpoint_id")]

    assert written("cp-1") == ["cp-1"]  # before its checkpoint, in a new chat
    for number in range(1, threads.CHECKPOINTS_KEPT + 2):
        save(f"cp-{number}")

    assert written("cp-1") == []  # its checkpoint went as a newer one was saved
    assert written("cp-2") == ["cp-2"]
    assert written("cp-9") == ["cp-2", "cp-9"]  # before its checkpoint


def test_the_memory_log_never_asks_the_system_for_a_thread_count(monkeypatch, caplog):
    """On Windows that reads every process while nothing else in the app can run: it stopped it for up to a
    minute, every minute."""
    import psutil

    import row_bot.stability as stability

    def whole_system(self):
        raise AssertionError("the memory log read every process")

    monkeypatch.setattr(psutil.Process, "num_threads", whole_system)
    with caplog.at_level("INFO", logger="row_bot.stability"):
        stability._log_memory_snapshot()
        stability._log_memory_snapshot("before")

    assert [record.message.split(" rss=")[0] for record in caplog.records] == ["perf: memory", "perf: snapshot before"]
