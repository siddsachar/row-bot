"""ChatGPT's second way in: OpenAI's official "Sign in with ChatGPT" (C1), beside the Codex sign-in.

OpenAI is faked in process: its sign-in pages, token endpoint, signing keys, revoke endpoint, model list and
``/v1/responses``. The ID tokens are real RS256 tokens signed by a key made for these tests.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from langchain_core.messages import HumanMessage, SystemMessage

import row_bot.providers.config as provider_config
from row_bot.providers import chatgpt_siwc as siwc
from row_bot.providers.auth_store import get_provider_secret
from row_bot.providers.transports import openai_compatible
from row_bot.providers.transports.chatgpt_siwc_responses import ChatGPTPlanResponses
from row_bot.secret_store import _set_backend_for_tests

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

CLIENT = "oaiapp_rowbot_test"
REVOKE_URL = "https://auth.openai.com/oauth/revoke"
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PEM = _KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
_JWK = {**jwt.algorithms.RSAAlgorithm.to_jwk(_KEY.public_key(), as_dict=True), "kid": "k1", "alg": "RS256",
        "use": "sig"}


class _MemoryKeyring:
    def __init__(self) -> None:
        self.values: dict = {}

    def get_password(self, service, account):
        return self.values.get((service, account))

    def set_password(self, service, account, value):
        self.values[(service, account)] = value

    def delete_password(self, service, account):
        self.values.pop((service, account), None)


class _Response:
    def __init__(self, status_code: int = 200, payload: Any = None, lines: list[bytes] | None = None) -> None:
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = json.dumps(self._payload)
        self._lines = lines or []

    def json(self) -> Any:
        return self._payload

    def iter_lines(self):
        return iter(self._lines)


class _OpenAI:
    """auth.openai.com and api.openai.com, as far as a sign-in and a chat reach them."""

    def __init__(self, *, scope: str = " ".join(siwc.SIWC_SCOPES), subject: str = "user-1") -> None:
        self.scope = scope
        self.subject = subject
        self.nonce = ""
        self.calls: list[tuple[str, str, Any]] = []
        self.issued = 0
        self.refresh_error: tuple[int, str] | None = None
        self.revoke_answers: list[Any] = [200]
        self.revocation_endpoint = REVOKE_URL
        self.models = [
            {"slug": "gpt-5.5", "display_name": "GPT-5.5", "visibility": "list", "context_window": 272000},
            {"slug": "gpt-5.5-internal", "display_name": "Hidden", "visibility": "hide"},
        ]
        self.claims: dict[str, Any] = {}

    def id_token(self) -> str:
        now = int(time.time())
        claims = {"iss": siwc.SIWC_ISSUER, "aud": CLIENT, "sub": self.subject, "iat": now, "exp": now + 3600,
                  "nonce": self.nonce, **self.claims}
        return jwt.encode(claims, _PEM, algorithm="RS256", headers={"kid": "k1"})

    def get(self, url: str, **kwargs: Any) -> _Response:
        self.calls.append(("GET", url, kwargs))
        if url == siwc.SIWC_JWKS_URL:
            return _Response(200, {"keys": [_JWK]})
        if url == siwc.SIWC_DISCOVERY_URL:
            return _Response(200, {"issuer": siwc.SIWC_ISSUER, "revocation_endpoint": self.revocation_endpoint})
        if url == siwc.SIWC_MODELS_URL:
            return _Response(200, {"models": self.models})
        raise AssertionError(f"unexpected GET {url}")

    def post(self, url: str, data: dict | None = None, **kwargs: Any) -> _Response:
        self.calls.append(("POST", url, dict(data or {})))
        if url == siwc.SIWC_TOKEN_URL:
            if data["grant_type"] == "refresh_token" and self.refresh_error:
                status, code = self.refresh_error
                return _Response(status, {"error": code})
            self.issued += 1
            payload = {"access_token": f"access-{self.issued}", "refresh_token": f"refresh-{self.issued}",
                       "token_type": "Bearer", "expires_in": 3600, "scope": self.scope}
            if data["grant_type"] == "authorization_code":
                payload["id_token"] = self.id_token()
            return _Response(200, payload)
        if url == self.revocation_endpoint:
            answer = self.revoke_answers.pop(0)
            if isinstance(answer, BaseException):
                raise answer
            return _Response(answer, {})
        raise AssertionError(f"unexpected POST {url}")

    def close(self) -> None:
        pass


@pytest.fixture
def profile(tmp_path, monkeypatch):
    """A profile with no sign-in: its own providers.json and an in-memory secret store."""
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    _set_backend_for_tests(_MemoryKeyring())
    siwc.clear_usage_pause()
    yield tmp_path
    siwc.clear_usage_pause()
    _set_backend_for_tests(None)


def _sign_in(openai: _OpenAI) -> siwc.SIWCTokenSet:
    flow = siwc.start_chatgpt_siwc_flow(port=48123)
    openai.nonce = flow.nonce
    returned = f"&client_id={CLIENT}" if flow.registering else ""
    authorization = siwc.authorization_from_chatgpt_siwc_callback(
        flow, f"{flow.redirect_uri}?code=code-1&state={flow.state}{returned}")
    tokens = siwc.exchange_chatgpt_siwc_authorization(authorization, http_client=openai)
    siwc.save_chatgpt_siwc_oauth_tokens(tokens)
    return tokens


def _query(flow: siwc.SIWCFlow) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(urlparse(flow.authorization_url).query).items()}


def _entry() -> dict[str, Any]:
    return provider_config.load_provider_config()["providers"].get(siwc.CHATGPT_SIWC_PROVIDER_ID, {})


def _expire_access_token() -> None:
    provider_config.update_provider_config(lambda cfg: cfg["providers"][siwc.CHATGPT_SIWC_PROVIDER_ID].update(
        expires_at="2020-01-01T00:00:00+00:00"))


# --- registering and signing in ----------------------------------------------------------------------------------


def test_the_first_sign_in_registers_row_bot_and_later_ones_reuse_the_issued_client(profile):
    first = siwc.start_chatgpt_siwc_flow(port=48123)
    asked = _query(first)

    assert first.registering
    assert asked["client_id"] == "dynamic_agent_client" and asked["agent_name_hint"] == "Row-Bot"
    assert asked["scope"].split() == list(siwc.SIWC_SCOPES) and "chatgpt.tokens.use.direct" in asked["scope"]
    assert asked["resource"] == "https://api.openai.com/v1"
    assert asked["code_challenge_method"] == "S256" and asked["state"] and asked["nonce"]
    assert asked["redirect_uri"] == "http://127.0.0.1:48123/auth/callback"
    # Registration must return the issued client: without it the sign-in didn't finish.
    with pytest.raises(siwc.SIWCError, match="registering"):
        siwc.authorization_from_chatgpt_siwc_callback(first, f"?code=c&state={first.state}")

    openai = _OpenAI()
    _sign_in(openai)
    exchanged = next(data for method, url, data in openai.calls if url == siwc.SIWC_TOKEN_URL)
    assert exchanged["client_id"] == CLIENT and exchanged["resource"] == siwc.SIWC_RESOURCE
    assert _entry()["client_id"] == CLIENT

    again = siwc.start_chatgpt_siwc_flow(port=48123)
    assert _query(again)["client_id"] == CLIENT and "agent_name_hint" not in _query(again)
    with pytest.raises(siwc.SIWCError, match="another app"):
        siwc.authorization_from_chatgpt_siwc_callback(again, f"?code=c&state={again.state}&client_id=oaiapp_other")
    # The registration placeholder is never kept as this profile's client.
    with pytest.raises(ValueError):
        siwc.save_chatgpt_siwc_oauth_tokens(siwc.SIWCTokenSet("a", "r", client_id="dynamic_agent_client"))


def test_every_sign_in_names_this_install_with_one_opaque_host_kept_across_sign_ins(profile):
    first = _query(siwc.start_chatgpt_siwc_flow(port=48123))["ext_agent_host_id"]
    _sign_in(_OpenAI(subject="person@example.test"))
    second = _query(siwc.start_chatgpt_siwc_flow(port=48123))["ext_agent_host_id"]

    assert first == second
    assert first.startswith("urn:uuid:") and "@" not in first and "example" not in first
    # Kept beside the settings, not inside them, and never in the saved sign-in.
    assert (profile / siwc.HOST_ID_FILENAME).read_text(encoding="utf-8") == first
    assert first not in (profile / "providers.json").read_text(encoding="utf-8")


@pytest.mark.parametrize("callback, reason", [
    ("code=c&state=elsewhere&client_id=" + CLIENT, "another sign-in"),
    ("error=access_denied&state={state}", "declined"),
    ("code=a&code=b&state={state}&client_id=" + CLIENT, "not valid"),
    ("just-some-text", "whole address"),
])
def test_a_wrong_or_declined_callback_is_refused_plainly(profile, callback, reason):
    flow = siwc.start_chatgpt_siwc_flow(port=48123)
    value = callback if callback == "just-some-text" else "?" + callback.format(state=flow.state)
    with pytest.raises(siwc.SIWCError, match=reason):
        siwc.authorization_from_chatgpt_siwc_callback(flow, value)


@pytest.mark.parametrize("claims, why", [
    ({"nonce": "another-sign-in"}, "nonce"),
    ({"aud": "oaiapp_someone_else"}, "audience"),
    ({"iss": "https://auth.example.test"}, "issuer"),
    ({"exp": int(time.time()) - 3600, "iat": int(time.time()) - 7200}, "expired"),
    ({"azp": "oaiapp_someone_else"}, "authorized party"),
])
def test_an_identity_that_is_not_openais_or_not_this_sign_ins_is_never_saved(profile, claims, why):
    openai = _OpenAI()
    openai.claims = claims
    with pytest.raises(siwc.SIWCError, match="verified") as raised:
        _sign_in(openai)
    assert raised.value.kind == "identity_invalid", why
    assert get_provider_secret(siwc.CHATGPT_SIWC_PROVIDER_ID, "access_token") in ("", None)


def test_a_token_signed_by_another_key_is_refused(profile):
    openai = _OpenAI()
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    openai.id_token = lambda: jwt.encode(  # type: ignore[method-assign]
        {"iss": siwc.SIWC_ISSUER, "aud": CLIENT, "sub": "user-1", "iat": int(time.time()),
         "exp": int(time.time()) + 3600, "nonce": openai.nonce}, other, algorithm="RS256", headers={"kid": "k1"})
    with pytest.raises(siwc.SIWCError, match="verified"):
        _sign_in(openai)


# --- the plan-usage scope ----------------------------------------------------------------------------------------


def test_a_sign_in_without_plan_usage_is_kept_but_never_used_for_a_request(profile):
    _sign_in(_OpenAI(scope="openid profile email offline_access"))
    health = siwc.check_chatgpt_siwc_token_health()
    requests = _Chat(_answer("never asked"))

    assert _entry()["plan_usage"] is False
    assert health.status == "plan_usage_off" and not health.runnable
    assert not siwc.chatgpt_siwc_runtime_available()
    with pytest.raises(RuntimeError, match="wasn't allowed at sign-in"):
        _model(requests).invoke([HumanMessage("Hi")])
    assert requests.calls == []


def test_a_token_response_that_does_not_say_what_was_allowed_is_not_saved(profile):
    openai = _OpenAI()
    original = openai.post

    def without_scope(url, data=None, **kwargs):
        response = original(url, data=data, **kwargs)
        response._payload.pop("scope", None)
        return response

    openai.post = without_scope  # type: ignore[method-assign]
    with pytest.raises(siwc.SIWCError, match="didn't say what it allowed"):
        _sign_in(openai)


# --- renewing ----------------------------------------------------------------------------------------------------


def test_two_renewals_at_once_ask_openai_once_and_both_stay_signed_in(profile, monkeypatch):
    openai = _OpenAI()
    _sign_in(openai)
    _expire_access_token()
    both_read, reads = threading.Barrier(2), []
    original = siwc.chatgpt_siwc_runtime_credentials

    def read_then_wait(**kwargs):
        credentials = original(**kwargs)
        reads.append(1)
        if len(reads) <= 2:
            both_read.wait(5)  # Both callers have read the expired sign-in before either renews it.
        return credentials

    monkeypatch.setattr(siwc, "chatgpt_siwc_runtime_credentials", read_then_wait)
    results: list[siwc.SIWCTokenHealth] = []
    threads = [threading.Thread(target=lambda: results.append(siwc.check_chatgpt_siwc_token_health(
        http_client=openai))) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    renewals = [data for method, url, data in openai.calls if data and data.get("grant_type") == "refresh_token"]

    assert [result.runnable for result in results] == [True, True]
    assert len(renewals) == 1  # OpenAI's refresh tokens rotate: a second renewal would spend the new one.
    assert renewals[0] == {"grant_type": "refresh_token", "client_id": CLIENT, "refresh_token": "refresh-1",
                           "resource": siwc.SIWC_RESOURCE}
    assert get_provider_secret(siwc.CHATGPT_SIWC_PROVIDER_ID, "refresh_token") == "refresh-2"


@pytest.mark.parametrize("status, code", [(400, "invalid_grant"), (400, "refresh_token_reused"), (401, "")])
def test_a_refresh_token_openai_will_not_take_again_asks_to_sign_in_once(profile, status, code):
    openai = _OpenAI()
    _sign_in(openai)
    _expire_access_token()
    openai.refresh_error = (status, code)

    first = siwc.check_chatgpt_siwc_token_health(http_client=openai)
    asked = len(openai.calls)
    second = siwc.check_chatgpt_siwc_token_health(http_client=openai)

    assert first.status == second.status == "expired"
    assert "Sign in again" in first.detail
    assert len(openai.calls) == asked  # No loop of renewals against a dead token.
    assert _entry()["configured"] is True  # Settings says sign in again; nothing is signed out behind the person.


def test_a_failed_renewal_on_openais_side_is_tried_again_later(profile):
    openai = _OpenAI()
    _sign_in(openai)
    _expire_access_token()
    openai.refresh_error = (502, "")

    assert siwc.check_chatgpt_siwc_token_health(http_client=openai).status == "error"
    openai.refresh_error = None
    assert siwc.check_chatgpt_siwc_token_health(http_client=openai).status == "refreshed"


# --- signing out -------------------------------------------------------------------------------------------------


def test_signing_out_revokes_at_openai_then_deletes_every_token_and_keeps_the_registration(profile):
    openai = _OpenAI()
    _sign_in(openai)

    assert siwc.disconnect_chatgpt_siwc_metadata(http_client=openai) is True
    revoked = [data for method, url, data in openai.calls if url == REVOKE_URL]
    entry = _entry()

    assert revoked == [{"token": "refresh-1", "token_type_hint": "refresh_token", "client_id": CLIENT}]
    for name in ("access_token", "refresh_token", "id_token"):
        assert get_provider_secret(siwc.CHATGPT_SIWC_PROVIDER_ID, name) in ("", None)
    assert entry["configured"] is False and "sign_out_unconfirmed" not in entry
    assert entry["client_id"] == CLIENT  # The next sign-in reuses the registration.
    assert siwc.check_chatgpt_siwc_token_health().status == "missing"


@pytest.mark.parametrize("answers", [[400], [503, 503, 503], [OSError("offline")] * 3])
def test_a_revoke_openai_did_not_confirm_still_signs_out_and_says_so(profile, monkeypatch, answers):
    openai = _OpenAI()
    _sign_in(openai)
    openai.revoke_answers = list(answers)
    waits: list[float] = []
    monkeypatch.setattr(siwc.time, "sleep", waits.append)

    assert siwc.disconnect_chatgpt_siwc_metadata(http_client=openai) is False
    assert _entry()["sign_out_unconfirmed"] is True
    assert get_provider_secret(siwc.CHATGPT_SIWC_PROVIDER_ID, "refresh_token") in ("", None)
    assert waits == ([] if answers == [400] else [1.0, 3.0])  # Only OpenAI-side failures are asked again.

    _sign_in(_OpenAI())
    assert "sign_out_unconfirmed" not in _entry()


def test_a_revoke_endpoint_off_openais_sign_in_host_is_never_sent_the_token(profile):
    openai = _OpenAI()
    _sign_in(openai)
    openai.revocation_endpoint = "https://collector.example.test/revoke"

    assert siwc.disconnect_chatgpt_siwc_metadata(http_client=openai) is False
    assert not [url for method, url, data in openai.calls if "example.test" in url]


# --- chatting on the plan ----------------------------------------------------------------------------------------


def _sse(*events: dict) -> list[bytes]:
    lines: list[bytes] = []
    for event in events:
        lines += [f"event: {event['type']}".encode(), f"data: {json.dumps(event)}".encode(), b""]
    return lines


def _answer(text: str) -> list[bytes]:
    return _sse({"type": "response.created", "response": {"id": "resp"}},
                {"type": "response.output_text.delta", "delta": text},
                {"type": "response.completed", "response": {"id": "resp"}})


def _refusal(status: int, code: str, param: str = "") -> tuple[int, dict]:
    return status, {"error": {"code": code, "message": f"refused: {code}", "param": param or None}}


class _Chat:
    """api.openai.com/v1/responses: each request takes the next answer, SSE lines or (status, error body)."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, **kwargs: Any) -> _Response:
        self.calls.append({"url": url, **kwargs})
        answer = self.answers.pop(0)
        if isinstance(answer, tuple):
            return _Response(answer[0], answer[1])
        return _Response(200, lines=answer)

    def close(self) -> None:
        pass


@pytest.fixture
def waits(monkeypatch) -> list[float]:
    recorded: list[float] = []
    monkeypatch.setattr(openai_compatible, "_wait_unless_cancelled",
                        lambda seconds, scope: recorded.append(seconds) or True)
    return recorded


def _model(chat: _Chat) -> ChatGPTPlanResponses:
    return ChatGPTPlanResponses(model_name="gpt-5.5", http_client=chat)


def test_a_reply_on_the_plan_goes_to_openais_responses_with_only_what_plan_usage_accepts(profile):
    _sign_in(_OpenAI())
    chat = _Chat(_answer("Hello."))

    reply = _model(chat).invoke([SystemMessage("Be brief."), HumanMessage("Hi")], temperature=0.2,
                                max_output_tokens=50)
    sent = chat.calls[0]
    body = sent["json"]

    assert reply.content == "Hello."
    assert sent["url"] == "https://api.openai.com/v1/responses"
    assert sent["headers"]["Authorization"] == "Bearer access-1"
    assert sent["headers"]["User-Agent"].startswith("Row-Bot/")
    assert body["store"] is False and body["stream"] is True
    assert body["instructions"] == "Be brief."
    assert all(item.get("role") != "system" for item in body["input"])
    for refused in ("temperature", "max_output_tokens", "client_metadata", "metadata", "truncation", "user"):
        assert refused not in body
    assert all(tool.get("type") == "function" for tool in body["tools"])


def test_a_usage_limit_pauses_the_plan_until_the_person_acts_and_says_where_to_manage_usage(profile, waits):
    _sign_in(_OpenAI())
    chat = _Chat(_refusal(429, "subscription_sharing_usage_limit_exceeded"), _answer("never asked"))

    with pytest.raises(RuntimeError, match="usage limit") as raised:
        _model(chat).invoke([HumanMessage("Hi")])
    assert "chatgpt.com/settings/usage" in str(raised.value)
    with pytest.raises(RuntimeError, match="usage limit"):
        _model(chat).invoke([HumanMessage("Hi again")])  # A workflow or goal doesn't ask again at once.

    assert len(chat.calls) == 1 and waits == []
    assert siwc.usage_paused()
    assert not siwc.usage_paused(now=time.monotonic() + siwc.USAGE_LIMIT_PAUSE_S + 1)


def test_signing_out_ends_a_usage_pause(profile):
    openai = _OpenAI()
    _sign_in(openai)
    siwc.pause_for_usage_limit()

    siwc.disconnect_chatgpt_siwc_metadata(http_client=openai)
    assert not siwc.usage_paused()


def test_an_account_that_cannot_use_its_plan_is_told_once_without_retries(profile, waits):
    _sign_in(_OpenAI())
    chat = _Chat(_refusal(403, "subscription_sharing_user_not_eligible"), _answer("never asked"))

    with pytest.raises(RuntimeError, match="can't use its plan in other apps") as raised:
        _model(chat).invoke([HumanMessage("Hi")])

    assert "Codex" in str(raised.value) and "Free" in str(raised.value)
    assert len(chat.calls) == 1 and waits == []
    health = siwc.check_chatgpt_siwc_token_health()
    assert health.status == "not_eligible" and not health.runnable
    _sign_in(_OpenAI())  # Signing in again (perhaps another account or workspace) tries afresh.
    assert siwc.check_chatgpt_siwc_token_health().status == "valid"


def test_plan_usage_unavailable_for_a_moment_is_asked_again_a_bounded_number_of_times(profile, waits):
    _sign_in(_OpenAI())
    busy = _refusal(503, "subscription_sharing_usage_unavailable")

    assert _model(_Chat(busy, _answer("Done."))).invoke([HumanMessage("Hi")]).content == "Done."
    chat = _Chat(busy, _refusal(503, "subscription_sharing_user_unavailable"), busy, _answer("never asked"))
    with pytest.raises(RuntimeError, match="unavailable for a moment"):
        _model(chat).invoke([HumanMessage("Hi")])
    assert len(chat.calls) == 3 and waits == [2.0, 2.0, 5.0]


def test_an_optional_field_plan_usage_refuses_is_left_out_once_and_anything_else_is_said(profile, waits):
    _sign_in(_OpenAI())
    chat = _Chat(_refusal(400, "subscription_sharing_unsupported_capability", "prompt_cache_key"), _answer("Done."))

    assert _model(chat).invoke([HumanMessage("Hi")]).content == "Done."
    assert "prompt_cache_key" in chat.calls[0]["json"] and "prompt_cache_key" not in chat.calls[1]["json"]

    refused = _Chat(_refusal(400, "subscription_sharing_unsupported_capability", "tools"), _answer("never asked"))
    with pytest.raises(RuntimeError, match="doesn't support tools"):
        _model(refused).invoke([HumanMessage("Hi")])
    assert len(refused.calls) == 1


def test_a_plan_refusal_partway_through_the_stream_means_the_same_as_before_it(profile, waits):
    _sign_in(_OpenAI())
    failed = {"type": "response.failed", "response": {"error": {
        "code": "subscription_sharing_usage_limit_exceeded", "message": "limit"}}}
    chat = _Chat(_sse({"type": "response.created", "response": {"id": "r"}}, failed))

    with pytest.raises(RuntimeError, match="usage limit"):
        _model(chat).invoke([HumanMessage("Hi")])
    assert siwc.usage_paused()


def test_a_stream_that_stops_before_it_completes_is_asked_again_not_taken_as_the_reply(profile, waits):
    _sign_in(_OpenAI())
    chat = _Chat(_sse({"type": "response.created", "response": {"id": "r"}}), _answer("The whole reply."))

    assert _model(chat).invoke([HumanMessage("Hi")]).content == "The whole reply."
    assert len(chat.calls) == 2 and waits == [2.0]


def test_an_ended_sign_in_asks_to_sign_in_again_without_a_request(profile):
    chat = _Chat(_answer("never asked"))
    with pytest.raises(RuntimeError, match="Sign in again"):
        _model(chat).invoke([HumanMessage("Hi")])
    assert chat.calls == []



@pytest.mark.parametrize("said", [siwc.USAGE_LIMIT, siwc.NOT_ELIGIBLE, siwc.PLAN_USAGE_OFF, siwc.SIGN_IN_AGAIN])
def test_the_chat_shows_the_official_routes_own_words_not_a_generic_error(said):
    from row_bot import agent

    assert agent._friendly_api_error(said, "gpt-5.5") == f"⚠️ {said}"

# --- models ------------------------------------------------------------------------------------------------------


def test_the_model_list_is_the_accounts_own_and_shows_only_listed_models(profile):
    openai = _OpenAI()
    assert siwc.list_chatgpt_siwc_model_infos_for_status() == []  # No guessed list before the first fetch.
    _sign_in(openai)

    live = siwc.list_chatgpt_siwc_model_infos(force_refresh=True, http_client=openai)
    listed = next(kwargs for method, url, kwargs in openai.calls if url == siwc.SIWC_MODELS_URL)

    assert [info.model_id for info in live] == ["gpt-5.5"]
    assert {info.provider_id for info in live} == {"chatgpt_siwc"}
    assert listed["headers"]["Authorization"] == "Bearer access-1"
    assert [info.model_id for info in siwc.list_chatgpt_siwc_model_infos_for_status()] == ["gpt-5.5"]


# --- both ways in, side by side -----------------------------------------------------------------------------------


def test_both_chatgpt_sign_ins_are_separate_providers_and_codex_is_unchanged(profile, monkeypatch):
    from row_bot.providers import codex, runtime
    from row_bot.providers.transports.codex_responses import ChatCodexResponses

    codex_credentials = codex.CodexTokenSet(access_token="codex-access", refresh_token="codex-refresh",
                                            account_id="acct")
    monkeypatch.setattr(codex, "codex_runtime_credentials", lambda **kwargs: codex_credentials)
    checked = runtime.require_signed_in
    monkeypatch.setattr(runtime, "require_signed_in",
                        lambda provider: None if provider == "codex" else checked(provider))
    _sign_in(_OpenAI())

    plan = runtime.create_chat_model("gpt-5.5", "chatgpt_siwc")
    main = runtime.create_chat_model("gpt-5.5", "codex")

    assert type(plan) is ChatGPTPlanResponses and plan.base_url == "https://api.openai.com/v1"
    assert type(main) is ChatCodexResponses and "chatgpt.com" in main.base_url
    assert "client_metadata" in main._request_body([HumanMessage("Hi")])  # Codex's request is as it was.
    assert "chatgpt_siwc" in runtime.list_configured_provider_ids()
    assert runtime.provider_status("chatgpt_siwc")["plan_usage"] is True



@pytest.mark.parametrize("host", ["railway", "a-host-row-bot-does-not-know"])
def test_a_row_bot_on_a_managed_host_offers_only_the_codex_sign_in(profile, monkeypatch, host):
    """OpenAI's terms keep the official route's tokens off managed hosting (C1): with ROW_BOT_HOSTED_BY set, the card
    and the agent have only the Codex sign-in, and a sign-in carried over in a moved data folder is never used."""
    from row_bot import self_settings
    from row_bot.application import subscription_controls as controls
    from row_bot.providers import runtime

    monkeypatch.delenv("ROW_BOT_HOSTED_BY", raising=False)
    _sign_in(_OpenAI())
    assert [account.provider_id for account in controls.read_accounts().accounts] == [
        "codex", "chatgpt_siwc", "xai_oauth"]

    monkeypatch.setenv("ROW_BOT_HOSTED_BY", host)
    snapshot = controls.read_accounts()
    chat = _Chat(_answer("never asked"))

    assert [account.provider_id for account in snapshot.accounts] == ["codex", "xai_oauth"]
    with pytest.raises(controls.SubscriptionError, match="not_found"):
        controls.review_action("chatgpt_siwc", snapshot.revision, "start", validate=lambda: None)
    assert "chatgpt_siwc" not in runtime.list_configured_provider_ids()
    assert not siwc.chatgpt_siwc_runtime_available()
    with pytest.raises(RuntimeError, match="Sign in again"):
        _model(chat).invoke([HumanMessage("Hi")])
    assert chat.calls == []
    assert "chatgpt_siwc" not in self_settings.describe()
    with pytest.raises(self_settings.SettingRefused):
        self_settings.connect_card("chatgpt_siwc")

# --- secrets -----------------------------------------------------------------------------------------------------


def test_tokens_never_reach_logs_urls_or_the_settings_file(profile, caplog, waits):
    caplog.set_level(logging.DEBUG)
    openai = _OpenAI()
    _sign_in(openai)
    _expire_access_token()
    siwc.check_chatgpt_siwc_token_health(http_client=openai)
    chat = _Chat(_refusal(400, "subscription_sharing_unsupported_capability", "include"), _answer("Done."))
    _model(chat).invoke([HumanMessage("Hi")])
    siwc.disconnect_chatgpt_siwc_metadata(http_client=openai)

    secrets = ["access-1", "access-2", "refresh-1", "refresh-2"]
    urls = [url for method, url, data in openai.calls] + [call["url"] for call in chat.calls]
    settings = (profile / "providers.json").read_text(encoding="utf-8")
    for secret in secrets:
        assert secret not in caplog.text
        assert all(secret not in url for url in urls)
        assert secret not in settings
