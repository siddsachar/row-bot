"""A request's access is checked again on the server's loop just before it acts. A busy loop is waited for; one that
gives no answer is a refusal, and the log says why."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import threading
import time
from functools import partial
from uuid import uuid4

import pytest

from row_bot.api.v1 import routes
from row_bot.api.v1.routes import result_from_loop
from row_bot.api.v1.security import ClientSecurity, ProtocolError
from tests.subsystem.client_protocol.test_attachment_thumbnails import _conversation
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap, client_app

pytestmark = pytest.mark.subsystem


async def _answer():
    return "checked"


@pytest.fixture
def server_loop():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(10)
    loop.close()


def test_a_busy_server_is_waited_for(server_loop):
    server_loop.call_soon_threadsafe(time.sleep, 0.2)
    assert result_from_loop(_answer(), server_loop, waits=200, each=0.05) == "checked"


def test_a_server_that_gives_no_answer_refuses_and_the_check_is_dropped(server_loop):
    dropped = threading.Event()

    async def never():
        try:
            await asyncio.Event().wait()
        finally:
            dropped.set()

    with pytest.raises(TimeoutError):
        result_from_loop(never(), server_loop, waits=2, each=0.05)
    assert dropped.wait(10)


def test_the_checks_own_refusal_comes_through(server_loop):
    async def refused():
        raise ProtocolError("origin_rejected", 403)

    with pytest.raises(ProtocolError, match="origin_rejected"):
        result_from_loop(refused(), server_loop)


def test_a_server_that_closes_ends_the_wait(server_loop):
    server_loop.call_soon_threadsafe(server_loop.stop)
    with pytest.raises(ProtocolError, match="authentication_required"):
        result_from_loop(asyncio.sleep(60), server_loop, waits=2000, each=0.05)


def test_a_server_that_closes_never_waits_for_a_request_that_waits_for_it(service, monkeypatch):  # noqa: F811
    """The file being attached holds the uploads, and its last check needs the loop that is closing them."""
    attaching, closing, checked = threading.Event(), threading.Event(), []
    clear = ClientSecurity.clear_worker_validations

    def close_starts(security):
        clear(security)
        closing.set()

    def register_attachment(*, validate, **_file):
        attaching.set()
        assert closing.wait(10)
        try:
            validate()
        except TimeoutError as error:  # A refusal is an answer too: the session may be over.
            checked.append(error)
        except ProtocolError:
            checked.append("refused")
        else:
            checked.append("allowed")
        return {}

    monkeypatch.setattr(ClientSecurity, "clear_worker_validations", close_starts)
    monkeypatch.setattr(routes, "result_from_loop", partial(result_from_loop, waits=20, each=0.05))
    monkeypatch.setattr(service, "register_attachment", register_attachment)
    with _client(service) as client:
        _, headers = bootstrap(client)
        started = client.post("/api/v1/uploads/sessions", headers=headers, json={
            "conversation_id": _conversation(client, headers), "name": "a.txt", "size_bytes": 1, "batch_id": str(uuid4()),
            "sha256": hashlib.sha256(b"a").hexdigest()})
        assert started.status_code == 200, started.text
        upload = f"/api/v1/uploads/{started.json()['upload_id']}"
        assert client.put(f"{upload}/chunks?offset=0", headers=headers, content=b"a").status_code == 200
        finishing = threading.Thread(target=client.post, args=(f"{upload}/complete",), daemon=True, kwargs={
            "headers": {**headers, "Idempotency-Key": str(uuid4())}, "json": {"command_id": str(uuid4())}})
        finishing.start()
        assert attaching.wait(10)
    assert checked in (["allowed"], ["refused"])


def _its_own_cause():
    error = OSError("own")
    raise error from error


def _each_others_cause():
    first, second = OSError("first"), KeyError("second")
    first.__cause__, second.__cause__ = second, first
    raise first


@pytest.mark.parametrize("fails", [_its_own_cause, _each_others_cause])
def test_errors_that_name_each_other_as_cause_still_get_an_answer(fails, caplog):
    client, chats, _ = client_app()
    chats.list_conversations = lambda *_args: fails()
    with client, caplog.at_level(logging.WARNING, logger="row_bot.api.v1.routes"):
        _, headers = bootstrap(client)
        assert client.get("/api/v1/conversations", headers=headers).status_code == 503
    assert "dependency_unavailable" in caplog.text


def test_an_unexpected_error_names_its_kind_and_place_in_the_log_never_its_words(caplog):
    client, chats, _ = client_app()

    def fails(*_args):
        raise OSError("C:/Users/fixture/private.txt")

    chats.list_conversations = fails
    with client, caplog.at_level(logging.WARNING, logger="row_bot.api.v1.routes"):
        _, headers = bootstrap(client)
        response = client.get("/api/v1/conversations", headers=headers)
    assert (response.status_code, response.json()["code"]) == (503, "dependency_unavailable")
    said = [record.getMessage() for record in caplog.records if "dependency_unavailable" in record.getMessage()]
    assert len(said) == 1 and "OSError" in said[0], said
    assert "private" not in caplog.text and "private" not in response.text
