"""A request's access is checked again on the server's loop just before it acts. A busy loop is waited for; one that
gives no answer is a refusal, and the log says why."""

from __future__ import annotations

import asyncio
import logging
import threading
import time

import pytest

from row_bot.api.v1.routes import result_from_loop
from row_bot.api.v1.security import ProtocolError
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


def _its_own_cause():
    error = OSError("own")
    raise error from error


def _each_others_cause():
    first, second = OSError("first"), KeyError("second")
    first.__cause__, second.__cause__ = second, first
    raise first


@pytest.mark.parametrize("fails", [_its_own_cause, _each_others_cause])
def test_errors_that_name_each_other_as_cause_still_get_an_answer(fails, caplog):
    client, service, _ = client_app()
    service.list_conversations = lambda *_args: fails()
    with client, caplog.at_level(logging.WARNING, logger="row_bot.api.v1.routes"):
        _, headers = bootstrap(client)
        assert client.get("/api/v1/conversations", headers=headers).status_code == 503
    assert "dependency_unavailable" in caplog.text


def test_an_unexpected_error_names_its_kind_and_place_in_the_log_never_its_words(caplog):
    client, service, _ = client_app()

    def fails(*_args):
        raise OSError("C:/Users/fixture/private.txt")

    service.list_conversations = fails
    with client, caplog.at_level(logging.WARNING, logger="row_bot.api.v1.routes"):
        _, headers = bootstrap(client)
        response = client.get("/api/v1/conversations", headers=headers)
    assert (response.status_code, response.json()["code"]) == (503, "dependency_unavailable")
    said = [record.getMessage() for record in caplog.records if "dependency_unavailable" in record.getMessage()]
    assert len(said) == 1 and "OSError" in said[0], said
    assert "private" not in caplog.text and "private" not in response.text
