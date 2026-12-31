"""Saved endpoint and picker controls against isolated canonical owners."""
from dataclasses import asdict
from types import SimpleNamespace
from uuid import uuid4

import pytest

from row_bot.application import provider_configuration_controls as controls
from row_bot.providers import auth_store, config, custom
from row_bot.runtime import admissions
from tests.subsystem.providers import test_provider_settings_controls as fixtures

store = fixtures.store
pytestmark = pytest.mark.subsystem


def fields(endpoint_id="synthetic"):
    return asdict(controls.ProviderEndpointFields(endpoint_id, "Synthetic endpoint", "http://127.0.0.1:8123/v1"))


def command(operation=None, value=None):
    if operation is None:
        operation = "provider.endpoint.save" if custom.get_custom_endpoint((value or fields())["endpoint_id"]) else "provider.endpoint.create"
    return {"command_id": str(uuid4()), "type": operation, "expected_revision": "0", "payload": {
        "configuration_revision": config.provider_config_revision(config.load_provider_config(strict=True)),
        "fields": fields() if value is None else value}}


def execute(value, **kwargs):
    return controls.execute_provider_configuration(owner_id="owner", key=value["command_id"], command=value,
        validate=kwargs.get("validate", lambda: None), validate_review=kwargs.get("validate_review", lambda _: None))


def test_rapid_mlx_is_a_server_type_and_its_endpoints_save(store):
    page = controls.read_provider_configuration()
    assert {"id": "rapid_mlx", "name": "Rapid-MLX"} in page.profiles

    execute(command("provider.endpoint.create", {**fields(), "profile": "rapid_mlx"}))
    saved = controls.read_provider_configuration().items[0].fields
    assert saved.profile == "rapid_mlx"

    execute(command("provider.endpoint.save", {**asdict(saved), "display_name": "Renamed endpoint"}))
    renamed = controls.read_provider_configuration().items[0].fields
    assert (renamed.display_name, renamed.profile) == ("Renamed endpoint", "rapid_mlx")


def test_an_added_checked_or_removed_endpoint_tells_every_open_window_to_read_its_models_again(store, monkeypatch):
    from row_bot.application.live_updates import live_updates

    heard = []

    def tells(act):
        before = live_updates.frame()["topics"]["models"]
        act()
        heard.append(live_updates.frame()["topics"]["models"] > before)

    monkeypatch.setattr(custom, "probe_custom_endpoint", lambda *_a, **_k: {"ok": True})
    tells(lambda: execute(command("provider.endpoint.create", fields())))
    tells(lambda: execute(command("provider.endpoint.probe", {"endpoint_id": "synthetic"})))
    tells(lambda: execute(command("provider.endpoint.delete", {"endpoint_id": "synthetic"})))
    assert heard == [True, True, True]


def test_saved_editor_no_network_or_secret_reads_and_preserves_unowned_metadata(store, monkeypatch):
    import httpx
    monkeypatch.setattr(httpx, "get", lambda *_a, **_k: pytest.fail("No implicit network"))
    monkeypatch.setattr(auth_store, "replace_provider_api_key", lambda *_a, **_k: pytest.fail("No credential writes"))
    monkeypatch.setattr(auth_store, "delete_provider_secret", lambda *_a, **_k: pytest.fail("No credential deletion"))
    first = command()
    execute(first)
    cfg = config.load_provider_config(strict=True)
    cfg["custom_endpoints"][0]["legacy_metadata"] = {"preserve": True}
    cfg["custom_endpoints"][0]["last_probe"] = {"classification": "agent_ready"}
    cfg["custom_endpoints"][0]["models"] = [{"id": "saved"}]
    cfg["unrelated"] = {"preserve": True}
    config.save_provider_config(cfg)
    changed = fields()
    changed["reasoning_mode"] = "on"
    execute(command(value=changed))
    result = config.load_provider_config(strict=True)
    assert result["unrelated"] == {"preserve": True}
    endpoint = result["custom_endpoints"][0]
    assert endpoint["legacy_metadata"] == {"preserve": True}
    assert "last_probe" not in endpoint and "models" not in endpoint
    snapshot = controls.read_provider_configuration()
    assert snapshot.items[0].probe_state == "unknown" and snapshot.items[0].model_count is None
    assert snapshot.items[0].runtime_state == "unknown"
    assert store.writes == []


INVALID_FIELDS = {
    "userinfo": {"base_url": "https://name:private@example.invalid/v1"},
    "query": {"base_url": "https://example.invalid/v1?token=private"},
    "fragment": {"base_url": "http://127.0.0.1:8123/v1#x"},
    "backslash": {"base_url": "http://127.0.0.1:8123\\v1"},
    "scheme": {"base_url": "ftp://127.0.0.1/v1"},
    "port-zero": {"base_url": "http://127.0.0.1:0/v1"},
    "no-host": {"base_url": "http:///v1"},
    "control-name": {"display_name": "a\x00b"},
    "long-name": {"display_name": "x" * 161},
    "vision-mode": {"vision_mode": "maybe"},
    "tool-mode": {"tool_mode": "maybe"},
    "reasoning-mode": {"reasoning_mode": "maybe"},
    "reasoning-flag": {"supports_reasoning_content": "yes"},
    "nested-secret": {"extra_body_json": '{"nested":{"api_key":"private"}}'},
    "large-extra": {"extra_body_json": '{"a": "' + "x" * 16_384 + '"}'},
    "nan-extra": {"extra_body_json": '{"a": NaN}'},
    "list-extra": {"extra_body_json": "[]"},
    "bool-context": {"context_window": True},
    "negative-budget": {"thinking_budget": -1},
    "large-budget": {"thinking_budget": 10_000_001},
    "bool-type": {"enabled": "false"},
    "bad-id": {"endpoint_id": "../escape"},
    "profile": {"profile": "unknown"},
}


@pytest.mark.parametrize("patch", list(INVALID_FIELDS.values()), ids=list(INVALID_FIELDS))
def test_invalid_configuration_never_saves(store, patch):
    before = config.CONFIG_PATH.read_bytes()
    with pytest.raises(config.ProviderConfigError):
        execute(command(value={**fields(), **patch}))
    assert config.CONFIG_PATH.read_bytes() == before and store.writes == []


def test_collision_identity_stale_revision_and_nonce_binding(store):
    first = command()
    execute(first)
    with pytest.raises(config.ProviderConfigError, match="revision_conflict"):
        execute({**first, "command_id": str(uuid4())})
    with pytest.raises(config.ProviderConfigError, match="provider_endpoint_identity_conflict"):
        execute(command(value={**fields(), "profile": "vllm"}))
    calls = []
    execute(command(value={**fields(), "enabled": False}), validate_review=lambda review: calls.append(review))
    assert len(calls) >= 3 and all(item == calls[0] for item in calls)
    assert custom.get_custom_endpoint("synthetic")["enabled"] is False


def test_where_a_saved_server_runs_is_the_persons_to_change(store):
    execute(command())
    assert custom.get_custom_endpoint("synthetic")["risk_label"] == "local_private"

    execute(command(value={**fields(), "execution_location": "remote"}))
    saved = custom.get_custom_endpoint("synthetic")
    assert (saved["execution_location"], saved["risk_label"]) == ("remote", "custom_endpoint")
    execute(command(value={**fields(), "execution_location": "local"}))
    assert custom.get_custom_endpoint("synthetic")["risk_label"] == "local_private"


def test_a_server_row_bot_runs_itself_stays_where_it_is(store):
    execute(command())
    cfg = config.load_provider_config(strict=True)
    cfg["custom_endpoints"][0]["managed"] = "local"
    config.save_provider_config(cfg)
    with pytest.raises(config.ProviderConfigError, match="provider_endpoint_identity_conflict"):
        execute(command(value={**fields(), "execution_location": "remote"}))


def test_receipt_failure_proves_publication_without_second_save(store, monkeypatch):
    value = command()
    complete = admissions.complete_command
    monkeypatch.setattr(admissions, "complete_command", lambda *_: (_ for _ in ()).throw(OSError("receipt failed")))
    with pytest.raises(OSError):
        execute(value)
    before = config.CONFIG_PATH.read_bytes()
    monkeypatch.setattr(admissions, "complete_command", complete)
    assert execute(value)["status"] == "completed"
    assert execute(value)["status"] == "completed"
    assert config.CONFIG_PATH.read_bytes() == before


PROVIDER = "custom_openai_synthetic"


def _keyed(*values):
    execute(command())
    for value in values or ("synthetic-older-key", "synthetic-saved-key"):
        auth_store.replace_provider_api_key(PROVIDER, value)
    assert auth_store.get_provider_secret(PROVIDER)


def _delete():
    return command("provider.endpoint.delete", {"endpoint_id": "synthetic"})


def _entries(store):
    return [account for _service, account in store.values if PROVIDER in account]


def test_removing_an_endpoint_deletes_every_copy_of_its_key_and_nothing_else(store):
    """U146: its question says that its saved key goes, but the key stayed in the keychain and in the settings."""
    _keyed()
    auth_store._set_session_provider_secret(PROVIDER, "api_key", "synthetic-session-key")
    others = {name: value for name, value in store.values.items() if PROVIDER not in name[1]}
    assert _entries(store) and others
    execute(_delete())
    assert custom.get_custom_endpoint("synthetic") is None
    assert PROVIDER not in config.load_provider_config(strict=True)["providers"]
    assert store.values == others and auth_store.get_provider_secret(PROVIDER) == ""
    execute(command())  # The same name again: nothing of the old key is there to use or to restore.
    assert auth_store.get_provider_secret(PROVIDER) == ""
    from row_bot.application.provider_custom_credentials import read_custom_provider_credentials
    assert not read_custom_provider_credentials(PROVIDER).recovery_available


def test_a_keychain_that_refuses_keeps_the_endpoint_and_its_key_so_remove_can_be_pressed_again(store, monkeypatch):
    _keyed()
    before = config.CONFIG_PATH.read_bytes(), dict(store.values)
    with monkeypatch.context() as locked:
        locked.setattr(store, "delete_password", lambda *_: (_ for _ in ()).throw(OSError("synthetic locked keychain")))
        with pytest.raises(controls.ProviderConfigError, match="provider_key_not_removed"):
            execute(_delete())
    assert (config.CONFIG_PATH.read_bytes(), store.values) == before
    assert auth_store.get_provider_secret(PROVIDER) == "synthetic-saved-key"
    execute(_delete())
    assert custom.get_custom_endpoint("synthetic") is None and not _entries(store)


def test_an_endpoint_whose_removal_cant_be_written_down_keeps_its_key(store, monkeypatch):
    _keyed()
    before = dict(store.values)
    monkeypatch.setattr(custom, "save_provider_config", lambda *_a, **_k: (_ for _ in ()).throw(OSError("synthetic full disk")))
    with pytest.raises(OSError):
        execute(_delete())
    assert store.values == before and auth_store.get_provider_secret(PROVIDER) == "synthetic-saved-key"


def _forgotten_before_5_6():
    """The endpoint is off the list, and its key was kept, as 5.5.2 left it."""
    cfg = config.load_provider_config(strict=True)
    cfg["custom_endpoints"] = []
    config.save_provider_config(cfg)


def test_the_key_of_an_endpoint_removed_before_goes_at_the_next_start(store):
    _keyed()
    _forgotten_before_5_6()
    others = {name: value for name, value in store.values.items() if PROVIDER not in name[1]}
    assert _entries(store)
    assert auth_store.clear_left_endpoint_keys() == 1
    assert store.values == others and PROVIDER not in config.load_provider_config(strict=True)["providers"]
    assert auth_store.clear_left_endpoint_keys() == 0


def test_an_endpoint_added_again_keeps_its_own_key_and_loses_the_removed_ones(store):
    _keyed()
    assert auth_store.clear_left_endpoint_keys() == 0  # Still there: its key is in use.
    assert auth_store.get_provider_secret(PROVIDER) == "synthetic-saved-key"
    _forgotten_before_5_6()
    execute(command())
    assert _entries(store) and auth_store.clear_left_endpoint_keys() == 1 and not _entries(store)
    auth_store.replace_provider_api_key(PROVIDER, "synthetic-new-key")
    assert auth_store.clear_left_endpoint_keys() == 0
    assert auth_store.get_provider_secret(PROVIDER) == "synthetic-new-key"


def test_a_keychain_that_would_ask_is_left_for_the_next_start(store, monkeypatch):
    _keyed()
    _forgotten_before_5_6()
    before = config.CONFIG_PATH.read_bytes(), dict(store.values)
    monkeypatch.setattr(auth_store.secret_store, "opens_without_asking", lambda: False)
    assert auth_store.clear_left_endpoint_keys() == 0
    assert (config.CONFIG_PATH.read_bytes(), store.values) == before


def test_page_search_covers_library_and_revision_rejects_stale_cursor(store):
    cfg = config.load_provider_config(strict=True)
    cfg["custom_endpoints"] = [custom.normalize_custom_endpoint({"id": f"saved-{i}", "name": f"Saved {i}", "base_url": "http://127.0.0.1/v1", "execution_location": "local"}) for i in range(41)]
    config.save_provider_config(cfg)
    page = controls.read_provider_configuration()
    assert len(page.items) == 20 and page.total == 41 and page.next_cursor
    assert controls.read_provider_configuration(query="saved-40").items[0].fields.endpoint_id == "saved-40"
    assert len(controls.read_provider_configuration(cursor=page.next_cursor).items) == 20
    config.update_provider_config(lambda value: value.update(unrelated=True))
    with pytest.raises(config.ProviderConfigError, match="cursor_expired"):
        controls.read_provider_configuration(cursor=page.next_cursor)


def test_probe_target_edit_prevents_old_url_models_from_publication(store, monkeypatch):
    import httpx
    execute(command())
    def get(*_args, **_kwargs):
        config.update_provider_config(lambda cfg: cfg["custom_endpoints"][0].update(base_url="http://127.0.0.1:8124/v1"))
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"data": [{"id": "stale-model"}]})
    monkeypatch.setattr(httpx, "get", get)
    with pytest.raises(custom.EndpointAuthorityError, match="revision_conflict"):
        custom.refresh_custom_endpoint_models("synthetic")
    assert "models" not in custom.get_custom_endpoint("synthetic")


def test_explicit_probe_cancellation_stops_before_next_network_effect(store, monkeypatch):
    import httpx
    execute(command())
    calls = []
    revoked = False
    def get(*_args, **_kwargs):
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"data": [{"id": "synthetic-model"}]})
    def post(*_args, **_kwargs):
        nonlocal revoked
        calls.append("post")
        revoked = True
        return SimpleNamespace(raise_for_status=lambda: None)
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(custom, "_probe_request", lambda method, *args, **kwargs: get() if method == "GET" else post())
    def validate():
        if revoked:
            raise config.ProviderConfigError("action_denied")
    with pytest.raises(custom.EndpointAuthorityError, match="action_denied"):
        execute(command("provider.endpoint.probe", {"endpoint_id": "synthetic"}), validate=validate)
    assert calls == ["post"]
    assert "last_probe" not in custom.get_custom_endpoint("synthetic")


@pytest.mark.parametrize("outcome", ["oversized", "blocked", "chunks", "revoked", "compressed"])
def test_strict_response_stream_is_bounded_cancelled_and_closed(store, monkeypatch, outcome):
    import asyncio
    import httpx
    from contextlib import asynccontextmanager
    closed = []
    checks = []
    class Response:
        status_code = 200
        headers = {"content-encoding": "gzip"} if outcome == "compressed" else {}
        request = httpx.Request("GET", "http://synthetic.invalid/models")
        def raise_for_status(self):
            pass
        async def aiter_raw(self):
            if outcome == "blocked":
                try:
                    await asyncio.Event().wait()
                finally:
                    closed.append("cancelled-reader")
            elif outcome == "oversized":
                yield b"x" * 33
            else:
                yield b""
                yield b'{"data":'
                yield b"[]}"
    class Client:
        def __init__(self, **kwargs):
            assert kwargs == {"follow_redirects": False}
        async def __aenter__(self):
            return self
        async def __aexit__(self, *_):
            closed.append("client")
        @asynccontextmanager
        async def stream(self, *_args, **kwargs):
            assert 0 < kwargs["timeout"] <= .02
            assert kwargs["headers"]["Accept-Encoding"] == "identity"
            try:
                yield Response()
            finally:
                closed.append("response")
    monkeypatch.setattr(httpx, "AsyncClient", Client)
    def validate():
        checks.append(True)
        if outcome == "revoked" and len(checks) >= 3:
            raise custom.EndpointAuthorityError("action_denied")
    if outcome == "chunks":
        result = custom._probe_request("GET", "http://synthetic.invalid/models", headers={}, timeout=.02,
            validate=validate, strict=True, maximum_bytes=32)
        assert result.json() == {"data": []} and len(checks) >= 4
    else:
        with pytest.raises(custom.EndpointAuthorityError, match={"oversized": "provider_response_too_large", "blocked": "provider_probe_limit", "revoked": "action_denied", "compressed": "provider_response_encoding_unsupported"}[outcome]):
            custom._probe_request("GET", "http://synthetic.invalid/models", headers={}, timeout=.02,
                validate=validate, strict=True, maximum_bytes=32)
    assert closed[-2:] == ["response", "client"]
    if outcome == "blocked":
        assert closed[0] == "cancelled-reader"


def test_create_collision_and_save_missing_never_overwrite(store):
    execute(command())
    before = config.CONFIG_PATH.read_bytes()
    with pytest.raises(config.ProviderConfigError, match="provider_endpoint_identity_conflict"):
        execute(command("provider.endpoint.create", {**fields(), "display_name": "Overwrite"}))
    with pytest.raises(config.ProviderConfigError, match="not_found"):
        execute(command("provider.endpoint.save", fields("missing")))
    assert config.CONFIG_PATH.read_bytes() == before


def test_receipt_read_is_passive_exact_owner_and_publication_bound(store, monkeypatch):
    from row_bot import tasks
    import sqlite3
    value = command()
    monkeypatch.setattr(admissions, "complete_command", lambda *_: (_ for _ in ()).throw(OSError("receipt unavailable")))
    with pytest.raises(OSError):
        execute(value)
    before = config.CONFIG_PATH.read_bytes()
    monkeypatch.setattr(config, "save_provider_config", lambda *_a, **_k: pytest.fail("Passive read"))
    monkeypatch.setattr(controls, "invalidate_provider_runtime", lambda: pytest.fail("Passive read"))
    def read(owner="owner"):
        return controls.read_provider_configuration_receipt(owner_id=owner, command_id=value["command_id"], validate=lambda: None)
    result = read()
    assert result == {"command_id": value["command_id"], "status": "completed", "configuration_revision": config.provider_config_revision(config.load_provider_config(strict=True))}
    assert read("other") is None and config.CONFIG_PATH.read_bytes() == before
    with sqlite3.connect(tasks._DB_PATH) as conn:
        assert conn.execute("SELECT status FROM client_commands WHERE command_id=?", (value["command_id"],)).fetchone()[0] != "completed"
        conn.execute("UPDATE client_commands SET type='task.create' WHERE command_id=?", (value["command_id"],))
    assert read() is None


def test_unpublished_receipt_remains_uncertain_and_late_authority_denies(store):
    value = command()
    admissions.claim_command("owner", value["command_id"], value, "provider_configuration")
    assert controls.read_provider_configuration_receipt(owner_id="owner", command_id=value["command_id"], validate=lambda: None)["status"] == "uncertain"
    calls = 0
    def validate():
        nonlocal calls
        calls += 1
        if calls == 3:
            raise config.ProviderConfigError("action_denied")
    with pytest.raises(config.ProviderConfigError, match="action_denied"):
        controls.read_provider_configuration_receipt(owner_id="owner", command_id=value["command_id"], validate=validate)


def test_strict_refresh_retains_pins_and_default_and_probe_redacts_remote_diagnostics(store, monkeypatch, caplog):
    execute(command())
    monkeypatch.setattr(custom, "_probe_request", lambda *_a, **_k: SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"data": [{"id": "saved"}]}))
    refreshed = custom.refresh_custom_endpoint_models("synthetic", strict=True)
    assert [item.model_id for item in refreshed] == ["saved"] and not refreshed.default_reset
    monkeypatch.setattr(custom, "_probe_request", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("synthetic-private-marker")))
    result = custom.probe_custom_endpoint("synthetic", strict=True)
    assert result["classification"] == "unavailable"
    assert "synthetic-private-marker" not in str(result) + config.CONFIG_PATH.read_text() + caplog.text


def test_nested_probe_stage_cannot_restart_overall_deadline(store, monkeypatch):
    execute(command())
    now = [10.0]
    monkeypatch.setattr(custom.time, "monotonic", lambda: now[0])
    endpoint = custom.get_custom_endpoint("synthetic")
    outer = custom._endpoint_probe_authority(endpoint, {}, lambda: None)
    now[0] = 129.0
    inner = custom._endpoint_probe_authority(endpoint, {}, outer)
    assert custom._endpoint_timeout(inner, 15) == 1
    now[0] = 130.0
    with pytest.raises(custom.EndpointAuthorityError, match="provider_probe_limit"):
        custom._endpoint_timeout(inner, 15)


def test_a_probe_that_runs_out_of_time_ends_definitely_and_keeps_the_last_check(store, monkeypatch):
    """R10: a probe of a busy server (a model still loading) ran out of time with a code nothing mapped, stayed
    unconfirmed and left Probe disabled until a restart. It is refused as too slow now, and the endpoint keeps
    the check it had: being slow once says nothing of what it can do."""
    execute(command())
    before = custom.get_custom_endpoint("synthetic").get("last_probe")

    def too_slow(*_args, **_kwargs):
        raise custom.EndpointAuthorityError("provider_probe_limit")

    monkeypatch.setattr(custom, "_probe_request", too_slow)
    probe = command("provider.endpoint.probe", {"endpoint_id": "synthetic"})
    with pytest.raises(config.ProviderConfigError, match="endpoint_slow"):
        execute(probe)
    receipt = controls.read_provider_configuration_receipt(
        owner_id="owner", command_id=probe["command_id"], validate=lambda: None)
    assert receipt["status"] == "rejected"
    assert custom.get_custom_endpoint("synthetic").get("last_probe") == before


def test_an_unreachable_endpoint_refresh_ends_definitely_and_says_so(store, monkeypatch):
    """B114: a refresh of an endpoint that doesn't answer stayed "unconfirmed"
    forever (the list hid behind "Check again" until a reload) and the
    endpoint still read as connected. The failure is definite now: the
    command is refused as unreachable and the endpoint reads Not reachable."""
    execute(command())

    def unreachable(*_args, **_kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr(custom, "_probe_request", unreachable)
    refresh = command("provider.endpoint.refresh", {"endpoint_id": "synthetic"})
    with pytest.raises(config.ProviderConfigError, match="endpoint_unreachable"):
        execute(refresh)
    receipt = controls.read_provider_configuration_receipt(
        owner_id="owner", command_id=refresh["command_id"], validate=lambda: None)
    assert receipt["status"] == "rejected"
    assert custom.get_custom_endpoint("synthetic")["last_probe"]["classification"] == "unavailable"
    assert "models" not in custom.get_custom_endpoint("synthetic")


def test_probe_checks_the_models_in_use_not_only_the_servers_first(store, monkeypatch, tmp_path):
    """T64: Probe checked whichever model the server listed first, so the one chosen kept saying "Row-Bot
    hasn't checked this server yet" and couldn't be used."""
    import sqlite3
    import sys

    execute(command())
    provider = custom.get_custom_endpoint("synthetic")["provider_id"]
    chats = tmp_path / "threads.db"
    with sqlite3.connect(chats) as connection:
        connection.execute("CREATE TABLE thread_meta (thread_id TEXT, model_override TEXT, updated_at TEXT)")
        connection.executemany("INSERT INTO thread_meta VALUES (?, ?, ?)", [
            ("a", f"model:{provider}:older", "2026-12-01"), ("b", f"model:{provider}:newer", "2026-12-02"),
            ("c", f"model:{provider}:main", "2026-12-03"), ("d", "model:openai:gpt-5", "2026-12-04")])
    monkeypatch.setitem(sys.modules, "row_bot.models",
                        SimpleNamespace(get_current_model=lambda: f"model:{provider}:main"))
    monkeypatch.setitem(sys.modules, "row_bot.threads", SimpleNamespace(DB_PATH=str(chats)))
    probed = []

    def probe(endpoint_id, model_id=None, **_kwargs):
        probed.append(model_id)
        return {"classification": "agent_ready"}

    monkeypatch.setattr(custom, "probe_custom_endpoint", probe)
    execute(command("provider.endpoint.probe", {"endpoint_id": "synthetic"}))
    assert probed == ["older", "newer", "main"]  # The main model last: the server shows its check.

    monkeypatch.setitem(sys.modules, "row_bot.models", SimpleNamespace(get_current_model=lambda: "model:openai:gpt-5"))
    monkeypatch.setitem(sys.modules, "row_bot.threads", SimpleNamespace(DB_PATH=str(tmp_path / "none.db")))
    probed.clear()
    execute(command("provider.endpoint.probe", {"endpoint_id": "synthetic"}))
    assert probed == [None]  # Nothing in use on it: the server's first, as before.
