from __future__ import annotations

from pathlib import Path
import threading
from types import SimpleNamespace
from typing import Callable

import pytest

from row_bot.native_client import (
    NativeClientBridge,
    NativeDocumentAuthority,
    NativePickerRequest,
    NativeSelectionAuthority,
    PyWebViewDriver,
    attach_native_client,
    safe_external_url,
)


pytestmark = pytest.mark.platform


def _picker_payload(**changes):
    payload = {"intentId": "intent_1", "intent": "open_existing",
               "conversationId": "conversation_1", "destination": "workspace"}
    payload.update(changes)
    return payload


class Driver:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.on_select: Callable[[], None] = lambda: None
        self.on_save: Callable[[], None] = lambda: None
        self.selected: str | None = "/synthetic/selected.txt"

    def capabilities(self) -> list[str]:
        return ["select_file", "select_folder", "clipboard_read", "clipboard_write", "open_external", "managed_window", "save"]

    def select(self, kind: str, start: str | None = None) -> str | None:
        self.calls.append("select:" + kind + (" in " + start if start else ""))
        self.on_select()
        return self.selected

    def clipboard_read(self) -> str:
        self.calls.append("clipboard_read")
        return "fixture clipboard"

    def clipboard_write(self, text: str) -> bool:
        self.calls.append("clipboard_write:" + text)
        return True

    def open_external(self, url: str) -> bool:
        self.calls.append("open_external:" + url)
        return True

    def managed_window(self, route: str) -> bool:
        self.calls.append("managed_window:" + route)
        return True

    def save(self, reference: str, suggested_name: str, authorized: Callable[[], bool]) -> bool:
        self.on_save()
        if not authorized():
            return False
        self.calls.append("save:" + reference)
        return True


@pytest.fixture
def native():
    driver = Driver()
    state = {"url": "http://localhost:8080/app-v2/", "clock": 100.0, "authorized": True}
    registered: list[tuple[NativePickerRequest, NativeSelectionAuthority, Path]] = []
    def authenticate(attestation, context):
        if attestation != "server_attestation" or context.instance_id != "instance":
            return None
        return NativeDocumentAuthority("session_1", "policy_1", "authority_1")
    def authorize(authority, context):
        return (state["authorized"] and authority.authority_grant == "authority_1"
                and context.instance_id == "instance" and context.window_id == "window")
    def register(request, authority, path: Path) -> str:
        registered.append((request, authority, path))
        return "fixture_reference"
    bridge = NativeClientBridge(instance_id="instance", window_id="window", origin="http://localhost:8080",
                                current_url=lambda: state["url"], driver=driver, register_selection=register,
                                authenticate_document=authenticate, authorize_document=authorize,
                                clock=lambda: state["clock"])
    proof = bridge._bind_loaded_document()
    assert proof
    assert bridge.native_client_dispatch(proof, "discover", {"attestation": "server_attestation"})["status"] == "ok"
    return bridge, proof, driver, state, registered


def test_native_selection_registers_backend_ref_and_never_returns_path(native) -> None:
    bridge, proof, driver, _, registered = native
    result = bridge.native_client_dispatch(proof, "select_file", _picker_payload())
    assert result == {"status": "ok", "value": {"reference": "fixture_reference", "kind": "file"}}
    request, authority, path = registered[0]
    assert request == NativePickerRequest("file", "intent_1", "open_existing", "conversation_1", "workspace")
    assert authority == NativeSelectionAuthority("instance", "session_1", "window", proof["epoch"],
                                                  "policy_1", "authority_1")
    assert path == Path("/synthetic/selected.txt")
    assert driver.calls == ["select:file"]
    driver.selected = None
    assert bridge.native_client_dispatch(proof, "select_folder", _picker_payload()) == {"status": "cancelled"}


@pytest.mark.parametrize("field,value", [("instanceId", "foreign"), ("windowId", "foreign"), ("epoch", 90), ("token", "fake")])
def test_spoofed_identity_cannot_invoke_driver(native, field: str, value: object) -> None:
    bridge, proof, driver, _, _ = native
    proof[field] = value
    assert bridge.native_client_dispatch(proof, "select_file", _picker_payload())["status"] == "unavailable"
    assert driver.calls == []


@pytest.mark.parametrize("change", ["foreign", "legacy", "reload", "close", "expiry"])
def test_navigation_reload_close_and_expiry_invalidate_proof(native, change: str) -> None:
    bridge, proof, driver, state, _ = native
    if change in {"foreign", "legacy"}:
        state["url"] = "https://foreign.invalid/app-v2/" if change == "foreign" else "http://localhost:8080/"
    elif change == "reload":
        assert bridge._bind_loaded_document() != proof
    elif change == "close":
        bridge._invalidate()
    else:
        state["clock"] += 1800
    assert bridge.native_client_dispatch(proof, "clipboard_read", {})["status"] == "unavailable"
    assert driver.calls == []


@pytest.mark.parametrize("path", ["/app-v2", "/app-v2?tab=monitor", "/app-v2/?tab=workflows",
                                  "/app-v2/conversations/tg%3A42", "/app-v2/settings/providers/"])
def test_home_its_tabs_and_encoded_conversations_keep_the_bridge(native, path: str) -> None:
    # Home is "/app-v2" with no trailing slash once the app navigates to it;
    # the bridge used to drop there, so the window kept reconnecting (B406).
    bridge, proof, driver, state, _ = native
    state["url"] = "http://localhost:8080" + path
    assert bridge.native_client_dispatch(proof, "clipboard_read", {})["status"] == "ok"
    assert bridge._bind_loaded_document() is not None


@pytest.mark.parametrize("path", ["/app-v2x", "/app-v2.html", "/app-v2/assets/index.js", "/api/v1/files",
                                  "/app-v2//x", "/app-v2/%zz"])
def test_other_pages_on_the_origin_never_get_the_bridge(native, path: str) -> None:
    bridge, proof, driver, state, _ = native
    state["url"] = "http://localhost:8080" + path
    assert bridge.native_client_dispatch(proof, "clipboard_read", {})["status"] == "unavailable"
    assert bridge._bind_loaded_document() is None
    assert driver.calls == []


def test_late_picker_and_save_do_not_register_or_write_after_navigation(native) -> None:
    bridge, proof, driver, _, registered = native
    driver.on_select = bridge._invalidate
    assert bridge.native_client_dispatch(proof, "select_file", _picker_payload())["status"] == "unavailable"
    assert not registered
    proof = bridge._bind_loaded_document()
    driver.on_save = bridge._invalidate
    assert bridge.native_client_dispatch(proof, "save", {"reference": "fixture", "name": "fixture.txt"})["status"] == "unavailable"
    assert driver.calls == ["select:file"]


@pytest.mark.parametrize("operation", ["select_file", "clipboard_read", "clipboard_write", "discover"])
def test_reentrant_trusted_callback_cannot_return_data_after_revocation(native, monkeypatch: pytest.MonkeyPatch,
                                                                     operation: str) -> None:
    bridge, proof, driver, _, _ = native
    payload = {}
    def revoked(value):
        bridge._invalidate()
        return value
    if operation == "select_file":
        payload = _picker_payload()
        monkeypatch.setattr(bridge, "_register", lambda _request, _authority, _path: revoked("fixture_reference"))
    elif operation == "clipboard_read":
        monkeypatch.setattr(driver, "clipboard_read", lambda: revoked("private fixture sentinel"))
    elif operation == "clipboard_write":
        monkeypatch.setattr(driver, "clipboard_write", lambda _text: revoked(True))
        payload = {"text": "fixture"}
    else:
        monkeypatch.setattr(driver, "capabilities", lambda: revoked(["discover"]))
    assert bridge.native_client_dispatch(proof, operation, payload) == {
        "status": "unavailable", "reason": "native_proof_required"}


@pytest.mark.parametrize("operation,payload", [
    ("open_external", {"url": "javascript:alert(1)"}), ("open_external", {"url": "https://user:secret@fixture.invalid/"}),
    ("managed_window", {"route": "https://foreign.invalid/"}), ("managed_window", {"route": "/app-v2/../api/launcher-shutdown"}),
    ("select_file", {"initial_dir": "/private"}), ("save", {"reference": "/private/file", "name": "a.txt"}),
    ("save", {"reference": "fixture", "name": "../file"}), ("clipboard_write", {"text": "x" * 65537}),
    ("shell", {"command": "anything"}),
])
def test_invalid_or_arbitrary_native_payloads_have_zero_effect(native, operation: str, payload: dict) -> None:
    bridge, proof, driver, _, registered = native
    assert bridge.native_client_dispatch(proof, operation, payload)["status"] == "unavailable"
    assert driver.calls == [] and registered == []


def test_all_narrow_operations_and_platform_discovery(native) -> None:
    bridge, proof, driver, _, _ = native
    discovery = bridge.native_client_dispatch(proof, "discover", {})
    assert discovery["value"]["kind"] == "pywebview"
    assert "token" not in discovery["value"]
    for operation, payload in [("clipboard_read", {}), ("clipboard_write", {"text": "fixture"}),
                               ("open_external", {"url": "https://example.invalid/help"}),
                               ("managed_window", {"route": "/app-v2/"}),
                               ("save", {"reference": "fixture_reference", "name": "fixture.txt"})]:
        assert bridge.native_client_dispatch(proof, operation, payload)["status"] == "ok"
    assert len(driver.calls) == 5


def test_buddy_placement_requires_capability_proof_and_closed_payload(native) -> None:
    bridge, proof, driver, _, _ = native
    calls = []
    driver.capabilities = lambda: ["buddy_placement"]
    driver.buddy_placement = lambda action, x, y: (
        calls.append((action, x, y)) or {"placement": "desktop" if action == "tear_off" else "docked", "visible": True}
    )
    assert bridge.native_client_dispatch(proof, "buddy_placement", {"action": "tear_off", "x": 500, "y": -200}) == {
        "status": "ok", "value": {"placement": "desktop", "visible": True}}
    assert bridge.native_client_dispatch(proof, "buddy_placement", {"action": "dock"})["status"] == "ok"
    # Actions are a closed set of shapes; which actions a window may use is its
    # role's decision (tests/subsystem/buddy/test_native_host.py).
    for payload in ({"action": "tear_off", "x": "500", "y": 1},
                    {"action": "tear_off", "x": 1, "y": 1, "port": 80},
                    {"action": "hide", "x": 1}, {"action": "minimize"},
                    {"action": "status", "path": "/private"}):
        assert bridge.native_client_dispatch(proof, "buddy_placement", payload)["status"] == "unavailable"
    assert calls == [("tear_off", 500, -200), ("dock", None, None)]
    bridge._invalidate()
    assert bridge.native_client_dispatch(proof, "buddy_placement", {"action": "status"})["status"] == "unavailable"
    assert len(calls) == 2


def test_pywebview_driver_advertises_only_injected_buddy_lifecycle() -> None:
    calls = []
    driver = PyWebViewDriver(
        SimpleNamespace(),
        buddy_placement=lambda action, x, y: (
            calls.append((action, x, y)) or {"placement": "desktop", "visible": True}
        ),
    )
    assert "buddy_placement" in driver.capabilities()
    assert driver.buddy_placement("tear_off", 320, -120) == {"placement": "desktop", "visible": True}
    assert calls == [("tear_off", 320, -120)]
    assert "buddy_placement" not in PyWebViewDriver(SimpleNamespace()).capabilities()


def test_no_backend_registrar_means_no_native_picker(native) -> None:
    _, _, driver, _, _ = native
    bridge = NativeClientBridge(
        instance_id="i", window_id="w", origin="http://localhost:8080",
        current_url=lambda: "http://localhost:8080/app-v2/", driver=driver,
        authenticate_document=lambda _attestation, _context: NativeDocumentAuthority("session", "policy", "grant"),
        authorize_document=lambda _authority, _context: True,
    )
    proof = bridge._bind_loaded_document()
    assert bridge.native_client_dispatch(proof, "discover", {"attestation": "attestation"})["status"] == "ok"
    assert bridge.native_client_dispatch(proof, "select_file", _picker_payload())["status"] == "unavailable"
    assert driver.calls == []


def test_native_exception_never_exposes_private_paths(native) -> None:
    bridge, proof, driver, _, _ = native
    def fail() -> None:
        raise RuntimeError("private path and secret sentinel")
    driver.on_select = fail
    assert bridge.native_client_dispatch(proof, "select_file", _picker_payload()) == {"status": "unavailable", "reason": "operation_failed"}


def test_a_saved_file_is_shown_in_its_folder_by_a_token_never_by_its_path(native, tmp_path: Path) -> None:
    """Show in folder after a Save dialog (5.3.3): the page gets a one-time token for the file chosen and
    the name the person gave it, never the path; an unknown or malformed token reveals nothing."""
    bridge, proof, driver, _, _ = native
    chosen = tmp_path / "launch-deck-final.pdf"
    chosen.write_bytes(b"%PDF")
    revealed: list[Path] = []
    driver.save = lambda reference, name, authorized: chosen if authorized() else False
    driver.reveal = lambda path: revealed.append(path) or True
    assert "reveal_saved" in bridge.native_client_dispatch(proof, "discover", {})["value"]["capabilities"]

    result = bridge.native_client_dispatch(proof, "save", {"reference": "save:" + "a" * 32, "name": "launch-deck.pdf"})
    assert result["status"] == "ok" and set(result["value"]) == {"saved", "name"}
    assert result["value"]["name"] == "launch-deck-final.pdf"  # Renamed in the dialog: the name chosen.
    assert str(tmp_path) not in str(result)
    token = result["value"]["saved"]

    assert bridge.native_client_dispatch(proof, "reveal_saved", {"saved": token}) == {"status": "ok", "value": None}
    assert revealed == [chosen]
    for wrong in ({"saved": "f" * 32}, {"saved": str(chosen)}, {"saved": token, "path": str(chosen)}, {}):
        assert bridge.native_client_dispatch(proof, "reveal_saved", wrong)["status"] == "unavailable", wrong
    chosen.unlink()  # Moved away since: nothing to show.
    assert bridge.native_client_dispatch(proof, "reveal_saved", {"saved": token})["status"] == "unavailable"
    assert revealed == [chosen]


def test_pywebview_driver_uses_exact_supplied_window_and_backend_save_guard(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import sys
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(OPEN="file", FOLDER="folder", SAVE="save")))
    calls = []
    chosen = str(tmp_path / "file")
    window = SimpleNamespace(create_file_dialog=lambda kind, **kwargs: calls.append((kind, kwargs)) or [chosen])
    saved = []
    driver = PyWebViewDriver(window, save_reference=lambda reference, path: saved.append((reference, path)) or True,
                             open_external=lambda url: calls.append(url) or True)
    assert driver.select("file") == chosen
    assert driver.select("folder") == chosen
    assert not driver.save("fixture", "fixture.txt", lambda: False)
    assert saved == []
    assert driver.save("fixture", "fixture.txt", lambda: True)
    assert saved == [("fixture", Path(chosen))]
    assert driver.clipboard_read() is None
    assert not driver.managed_window("/app-v2/")


def test_a_save_dialog_answering_one_path_saves_exactly_there(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """pywebview's Windows and macOS save dialogs answer a plain string, not a
    tuple: the export was written to a file named after the drive letter in
    the app's working folder, and the app said it was saved (B238)."""
    import sys
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(OPEN=10, FOLDER=20, SAVE=30)))
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))
    (tmp_path / "Downloads").mkdir()
    chosen = str(tmp_path / "Downloads" / "conversation-export.pdf")
    answer: dict[str, object] = {"value": chosen}
    dialogs: list[tuple[int, dict]] = []
    window = SimpleNamespace(create_file_dialog=lambda kind, **kwargs: dialogs.append((kind, kwargs)) or answer["value"])
    saved: list[tuple[str, Path]] = []
    driver = PyWebViewDriver(window, save_reference=lambda reference, path: saved.append((reference, path)) or True)

    assert driver.save("fixture", "conversation-export.pdf", lambda: True) == Path(chosen)
    assert saved == [("fixture", Path(chosen))]
    # The dialog opens in Downloads with the suggested name (pywebview's own
    # Windows default folder has no drive).
    assert dialogs[0] == (30, {"save_filename": "conversation-export.pdf", "directory": str(tmp_path / "Downloads")})
    # A one-item tuple (GTK, Qt) is the same choice.
    answer["value"] = (chosen,)
    assert driver.save("fixture", "conversation-export.pdf", lambda: True) == Path(chosen)
    assert saved[-1] == ("fixture", Path(chosen))
    # A cancelled dialog writes nothing and says so.
    answer["value"] = None
    assert driver.save("fixture", "conversation-export.pdf", lambda: True) is None
    # A relative answer is refused, never resolved against the working folder.
    for relative in ("C", ("C",), "export.pdf"):
        answer["value"] = relative
        assert driver.save("fixture", "conversation-export.pdf", lambda: True) is False
    assert len(saved) == 2


def test_a_picker_answering_one_path_or_a_relative_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import sys
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(OPEN=10, FOLDER=20, SAVE=30)))
    answer: dict[str, object] = {"value": str(tmp_path)}
    window = SimpleNamespace(create_file_dialog=lambda _kind, **_kwargs: answer["value"])
    driver = PyWebViewDriver(window)
    assert driver.select("folder") == str(tmp_path)
    answer["value"] = (str(tmp_path),)
    assert driver.select("folder") == str(tmp_path)
    answer["value"] = ()
    assert driver.select("file") is None
    for relative in ("C", ("C",)):
        answer["value"] = relative
        with pytest.raises(ValueError):
            driver.select("file")


def test_a_save_the_host_could_not_write_is_reported_not_saved(native) -> None:
    bridge, proof, driver, _, _ = native
    driver.save = lambda _reference, _name, _authorized: False
    assert bridge.native_client_dispatch(proof, "save", {"reference": "fixture", "name": "fixture.txt"}) == {
        "status": "unavailable", "reason": "save_failed"}


def test_trusted_attach_installs_document_scoped_hook_and_revokes_on_events() -> None:
    class Event:
        def __init__(self):
            self.handlers = []
        def __iadd__(self, handler):
            self.handlers.append(handler)
            return self
        def fire(self):
            for handler in self.handlers:
                handler()
    scripts = []
    exposed = []
    window = SimpleNamespace(uid="window", get_current_url=lambda: "http://localhost:8080/app-v2/",
                             events=SimpleNamespace(before_load=Event(), closed=Event(), loaded=Event()),
                             expose=lambda *callbacks: exposed.extend(callbacks), evaluate_js=scripts.append)
    bridge = attach_native_client(window, instance_id="i", origin="http://localhost:8080", driver=Driver())
    window.events.loaded.fire()
    assert sorted(callback.__name__ for callback in exposed) == ["native_client_dispatch", "native_client_rebind"]
    assert "__ROW_BOT_NATIVE_CLIENT__" in scripts[0] and "localStorage" not in scripts[0]
    assert "row-bot-native-ready" in scripts[0]
    assert bridge._token
    window.events.before_load.fire()
    assert not bridge._token



def test_the_endpoint_reaches_a_page_whose_policy_refuses_eval() -> None:
    """On macOS, pywebview's evaluate_js wraps a script in eval(), which the
    shell's Content Security Policy refuses: the page never got its endpoint
    and said "Desktop features are reconnecting" for good. The host runs the
    script as is instead."""
    class Event:
        def __init__(self):
            self.handlers = []
        def __iadd__(self, handler):
            self.handlers.append(handler)
            return self
        def fire(self):
            for handler in self.handlers:
                handler()

    def refuse_eval(_script):
        raise RuntimeError("EvalError: Refused to evaluate a string as JavaScript because 'unsafe-eval' is not allowed")

    scripts = []
    exposed = []
    window = SimpleNamespace(uid="window", get_current_url=lambda: "http://localhost:8080/app-v2/",
                             events=SimpleNamespace(before_load=Event(), closed=Event(), loaded=Event()),
                             expose=lambda *callbacks: exposed.extend(callbacks),
                             evaluate_js=refuse_eval, run_js=scripts.append)
    bridge = attach_native_client(window, instance_id="i", origin="http://localhost:8080", driver=Driver())
    window.events.loaded.fire()
    assert "__ROW_BOT_NATIVE_CLIENT__" in scripts[0]
    assert bridge._token
    rebind = next(callback for callback in exposed if callback.__name__ == "native_client_rebind")
    assert rebind() == {"status": "ok"}
    assert len(scripts) == 2

@pytest.mark.parametrize("value", ["file:///secret", "//example.invalid", "https://example.invalid:bad", "https://example.invalid/\n", "https://a\\b", "data:text/html,test"])
def test_external_url_schemes_and_malformed_values(value: str) -> None:
    assert safe_external_url(value) is None


def test_trusted_shell_composition_cannot_bind_remote_content() -> None:
    with pytest.raises(ValueError, match="native_origin_must_be_loopback"):
        NativeClientBridge(instance_id="i", window_id="w", origin="https://remote.invalid",
                           current_url=lambda: "https://remote.invalid/app-v2/", driver=Driver())


def test_foreign_navigation_rejection_cannot_restore_old_proof_by_returning(native) -> None:
    bridge, proof, driver, state, _ = native
    state["url"] = "https://remote.invalid/"
    assert bridge.native_client_dispatch(proof, "clipboard_read", {})["status"] == "unavailable"
    state["url"] = "http://localhost:8080/app-v2/"
    assert bridge.native_client_dispatch(proof, "clipboard_read", {})["status"] == "unavailable"
    assert driver.calls == []


def test_workspace_picker_is_explicit_and_headless_default_stays_unavailable(monkeypatch, tmp_path):
    import sys
    from row_bot.application.folder_selections import select_existing_folder
    from row_bot.application.client_platform import ClientPlatformError
    from row_bot.native_client import select_existing_workspace_folder
    calls = []
    window = SimpleNamespace(create_file_dialog=lambda kind, **kwargs: calls.append((kind, kwargs)) or [str(tmp_path)])
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(windows=[window], FileDialog=SimpleNamespace(FOLDER=17)))
    with pytest.raises(ClientPlatformError, match="capability_unavailable"):
        select_existing_folder()
    assert not calls
    assert select_existing_workspace_folder() == tmp_path
    assert calls == [(17, {"allow_multiple": False})]
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(windows=[]))
    with pytest.raises(ClientPlatformError, match="capability_unavailable"):
        select_existing_workspace_folder()


def test_native_capabilities_require_current_authenticated_attestation() -> None:
    driver = Driver()
    state = {"authorized": True, "url": "http://localhost:8080/app-v2/"}
    consumed: set[str] = set()

    def authenticate(attestation, context):
        if attestation in consumed or attestation != "one_time_attestation":
            return None
        consumed.add(attestation)
        return NativeDocumentAuthority("session", "policy", "current_grant")

    bridge = NativeClientBridge(
        instance_id="instance", window_id="window", origin="http://localhost:8080",
        current_url=lambda: state["url"], driver=driver,
        authenticate_document=authenticate,
        authorize_document=lambda authority, context: (
            state["authorized"] and authority.authority_grant == "current_grant"
            and context.instance_id == "instance" and context.window_id == "window"
        ),
    )
    proof = bridge._bind_loaded_document()
    assert proof
    assert bridge.native_client_dispatch(proof, "discover", {}) == {
        "status": "unavailable", "reason": "native_authentication_required"}
    assert bridge.native_client_dispatch(proof, "discover", {"attestation": "wrong"}) == {
        "status": "unavailable", "reason": "native_authentication_required"}
    assert driver.calls == []
    assert bridge.native_client_dispatch(
        proof, "discover", {"attestation": "one_time_attestation"})["status"] == "ok"
    state["authorized"] = False
    # The document is still bound; only its grant was refused (B102).
    assert bridge.native_client_dispatch(proof, "clipboard_read", {}) == {
        "status": "unavailable", "reason": "native_authentication_required"}
    state["authorized"] = True
    assert bridge.native_client_dispatch(proof, "clipboard_read", {})["status"] == "unavailable"
    assert bridge.native_client_dispatch(
        proof, "discover", {"attestation": "one_time_attestation"})["status"] == "unavailable"
    assert driver.calls == []


def test_picker_cancel_consumes_exact_intent_without_registering_path(native, monkeypatch) -> None:
    bridge, proof, driver, _, registered = native
    cancelled = []
    driver.selected = None
    monkeypatch.setattr(
        bridge, "_cancel_selection",
        lambda request, authority: cancelled.append((request, authority)),
    )
    assert bridge.native_client_dispatch(proof, "select_folder", _picker_payload()) == {
        "status": "cancelled"}
    assert registered == []
    assert cancelled[0][0].selection_kind == "folder"
    assert cancelled[0][0].intent_id == "intent_1"
    assert cancelled[0][1].session_id == "session_1"


@pytest.mark.parametrize("field", ["intentId", "intent", "conversationId", "destination"])
def test_picker_rejects_missing_exact_scope_field(native, field: str) -> None:
    bridge, proof, driver, _, registered = native
    payload = _picker_payload()
    del payload[field]
    assert bridge.native_client_dispatch(proof, "select_folder", payload) == {
        "status": "unavailable", "reason": "invalid_request"}
    assert driver.calls == [] and registered == []


def test_late_registrar_completion_after_cross_thread_revocation_returns_no_reference(native) -> None:
    bridge, proof, driver, _, registered = native
    entered = threading.Event()
    release = threading.Event()
    result = []

    def register(request, authority, path):
        registered.append((request, authority, path))
        entered.set()
        assert release.wait(2)
        return "late_reference"

    bridge._register = register
    worker = threading.Thread(
        target=lambda: result.append(
            bridge.native_client_dispatch(proof, "select_folder", _picker_payload())
        )
    )
    worker.start()
    assert entered.wait(2)
    bridge._invalidate()
    release.set()
    worker.join(2)
    assert result == [{"status": "unavailable", "reason": "native_proof_required"}]
    assert "late_reference" not in str(result)


def test_terminal_open_is_exact_native_authority_and_revocation_closes_document() -> None:
    opened = []
    revoked = []
    bridge = NativeClientBridge(
        instance_id="instance",
        window_id="window",
        origin="http://localhost:8080",
        current_url=lambda: "http://localhost:8080/app-v2/",
        driver=Driver(),
        authenticate_document=lambda _token, _context: NativeDocumentAuthority(
            "session", "policy", "grant"
        ),
        authorize_document=lambda _authority, _context: True,
        open_terminal=lambda authority, conversation: opened.append(
            (authority, conversation)
        )
        or "terminal_reference",
        revoke_document=lambda authority, context: revoked.append((authority, context)),
    )
    proof = bridge._bind_loaded_document()
    assert proof
    discovery = bridge.native_client_dispatch(
        proof, "discover", {"attestation": "server_attestation"}
    )
    assert "terminal_open" in discovery["value"]["capabilities"]
    assert bridge.native_client_dispatch(
        proof, "terminal_open", {"conversationId": "conversation_1"}
    ) == {"status": "ok", "value": {"terminalId": "terminal_reference"}}
    authority, conversation = opened[0]
    assert authority == NativeSelectionAuthority(
        "instance", "session", "window", proof["epoch"], "policy", "grant"
    )
    assert conversation == "conversation_1"
    bridge._invalidate()
    assert len(revoked) == 1
    assert revoked[0][0] == NativeDocumentAuthority("session", "policy", "grant")


@pytest.mark.parametrize(
    "payload",
    [{}, {"conversationId": "bad/path"}, {"conversationId": None, "extra": True}],
)
def test_terminal_open_rejects_unscoped_or_malformed_payload(payload) -> None:
    opened = []
    bridge = NativeClientBridge(
        instance_id="instance",
        window_id="window",
        origin="http://localhost:8080",
        current_url=lambda: "http://localhost:8080/app-v2/",
        driver=Driver(),
        authenticate_document=lambda _token, _context: NativeDocumentAuthority(
            "session", "policy", "grant"
        ),
        authorize_document=lambda _authority, _context: True,
        open_terminal=lambda authority, conversation: opened.append(
            (authority, conversation)
        )
        or "terminal_reference",
    )
    proof = bridge._bind_loaded_document()
    assert proof
    assert bridge.native_client_dispatch(
        proof, "discover", {"attestation": "server_attestation"}
    )["status"] == "ok"
    assert bridge.native_client_dispatch(proof, "terminal_open", payload)["status"] == "unavailable"
    assert opened == []


def _external_terminal_bridge(open_external_terminal=None, state=None):
    state = state if state is not None else {"url": "http://localhost:8080/app-v2/"}
    bridge = NativeClientBridge(
        instance_id="instance",
        window_id="window",
        origin="http://localhost:8080",
        current_url=lambda: state["url"],
        driver=Driver(),
        authenticate_document=lambda _token, _context: NativeDocumentAuthority(
            "session", "policy", "grant"
        ),
        authorize_document=lambda _authority, _context: True,
        open_external_terminal=open_external_terminal,
    )
    proof = bridge._bind_loaded_document()
    assert proof
    discovery = bridge.native_client_dispatch(
        proof, "discover", {"attestation": "server_attestation"}
    )
    assert discovery["status"] == "ok"
    return bridge, proof, discovery["value"]["capabilities"]


def test_terminal_external_passes_exact_authority_and_only_a_conversation_id() -> None:
    opened = []
    bridge, proof, capabilities = _external_terminal_bridge(
        lambda authority, conversation: opened.append((authority, conversation)) or True
    )
    assert "terminal_external" in capabilities
    assert bridge.native_client_dispatch(
        proof, "terminal_external", {"conversationId": "conversation_1"}
    ) == {"status": "ok", "value": None}
    assert bridge.native_client_dispatch(
        proof, "terminal_external", {"conversationId": None}
    ) == {"status": "ok", "value": None}
    assert opened == [
        (NativeSelectionAuthority("instance", "session", "window", proof["epoch"], "policy", "grant"),
         "conversation_1"),
        (NativeSelectionAuthority("instance", "session", "window", proof["epoch"], "policy", "grant"), None),
    ]


@pytest.mark.parametrize("payload", [
    {}, {"conversationId": "bad/path"}, {"conversationId": 7},
    {"conversationId": None, "path": "C:\\Users"}, {"folder": "/home/person"},
])
def test_terminal_external_never_takes_a_path_or_extra_fields(payload) -> None:
    opened = []
    bridge, proof, _ = _external_terminal_bridge(
        lambda authority, conversation: opened.append(conversation) or True
    )
    assert bridge.native_client_dispatch(proof, "terminal_external", payload) == {
        "status": "unavailable", "reason": "invalid_request"}
    assert opened == []


def test_terminal_external_is_absent_without_its_host_callback_and_reports_failure() -> None:
    bridge, proof, capabilities = _external_terminal_bridge()
    assert "terminal_external" not in capabilities
    assert bridge.native_client_dispatch(
        proof, "terminal_external", {"conversationId": None})["status"] == "unavailable"
    bridge, proof, _ = _external_terminal_bridge(lambda _authority, _conversation: False)
    assert bridge.native_client_dispatch(
        proof, "terminal_external", {"conversationId": None}) == {"status": "unavailable", "reason": "unsupported"}


def test_terminal_external_after_navigation_returns_no_success() -> None:
    state = {"url": "http://localhost:8080/app-v2/"}

    def navigate_away(_authority, _conversation):
        state["url"] = "https://elsewhere.invalid/"
        return True

    bridge, proof, _ = _external_terminal_bridge(navigate_away, state)
    assert bridge.native_client_dispatch(
        proof, "terminal_external", {"conversationId": None}
    ) == {"status": "unavailable", "reason": "native_proof_required"}


def _buddy_bridge(url: str, driver: PyWebViewDriver) -> tuple[NativeClientBridge, dict]:
    state = {"url": url}
    bridge = NativeClientBridge(
        instance_id="instance", window_id="window", origin="http://localhost:8080",
        current_url=lambda: state["url"], driver=driver,
        authenticate_document=lambda _token, _context: NativeDocumentAuthority("session", "policy", "grant"),
        authorize_document=lambda _authority, _context: True,
        shell_path="/app-v2/buddy-overlay",
    )
    return bridge, state


def test_desktop_buddy_bridge_is_bound_to_its_document_and_its_operations() -> None:
    calls: list[tuple] = []
    driver = PyWebViewDriver(
        SimpleNamespace(),
        read_clipboard=lambda: calls.append(("clipboard",)) or "secret",
        buddy_placement=lambda action, x, y: calls.append(("placement", action)) or {
            "placement": "desktop", "visible": True},
        read_buddy_target=lambda: {"conversationId": "conversation-1", "revision": 4},
        show_main_window=lambda conversation, target=None: calls.append(
            ("main", conversation) if target is None else ("main", conversation, target)) or True,
        allowed=frozenset({"buddy_placement", "buddy_follow", "main_window"}),
    )
    bridge, state = _buddy_bridge("http://localhost:8080/app-v2/buddy-overlay", driver)
    proof = bridge._bind_loaded_document()
    discovered = bridge.native_client_dispatch(proof, "discover", {"attestation": "server_attestation"})
    assert sorted(discovered["value"]["capabilities"]) == ["buddy_follow", "buddy_placement", "main_window"]
    assert bridge.native_client_dispatch(proof, "clipboard_read", {})["status"] == "unavailable"
    assert bridge.native_client_dispatch(proof, "open_external", {"url": "https://fixture.invalid/"})[
        "status"] == "unavailable"
    assert bridge.native_client_dispatch(proof, "buddy_follow", {}) == {
        "status": "ok", "value": {"conversationId": "conversation-1", "revision": 4}}
    # This window only follows: publishing is refused before the driver acts.
    assert bridge.native_client_dispatch(proof, "buddy_follow", {"conversationId": "conversation-2"})[
        "status"] == "unavailable"
    assert bridge.native_client_dispatch(proof, "main_window", {"conversationId": None})["status"] == "ok"
    for payload in ({"conversationId": "a b"}, {"conversationId": 1}, {}, {"conversationId": None, "x": 1}):
        assert bridge.native_client_dispatch(proof, "main_window", payload)["status"] == "unavailable"
    # A Proactive place (For you, Drafts, a draft, a moment's Why this?) instead of a conversation.
    assert bridge.native_client_dispatch(proof, "main_window", {"conversationId": None, "target": "why:0123456789abcdef"})[
        "status"] == "ok"
    for payload in ({"conversationId": None, "target": "settings"}, {"conversationId": "c1", "target": "for-you"},
                    {"target": "for-you"}, {"conversationId": None, "target": 1}):
        assert bridge.native_client_dispatch(proof, "main_window", payload)["status"] == "unavailable"
    for payload in ({"action": "ready"}, {"action": "hide"}):
        assert bridge.native_client_dispatch(proof, "buddy_placement", payload)["status"] == "ok"
    for payload in ({"action": "ready", "x": 1}, {"action": "collapse"}, {"action": "tear_off", "x": True, "y": 1}):
        assert bridge.native_client_dispatch(proof, "buddy_placement", payload)["status"] == "unavailable"
    assert calls == [("main", None), ("main", None, "why:0123456789abcdef"), ("placement", "ready"),
                     ("placement", "hide")]
    # Any other /app-v2 document in this window has no bridge at all.
    state["url"] = "http://localhost:8080/app-v2/"
    assert bridge.native_client_dispatch(proof, "buddy_follow", {})["status"] == "unavailable"
    assert bridge._bind_loaded_document() is None


def test_buddy_follow_answers_and_roles_are_validated() -> None:
    with pytest.raises(ValueError):
        PyWebViewDriver(SimpleNamespace(), publish_buddy_target=lambda _c: None,
                        read_buddy_target=lambda: None)
    with pytest.raises(ValueError):
        NativeClientBridge(instance_id="i", window_id="w", origin="http://localhost:8080",
                           current_url=lambda: None, driver=Driver(), shell_path="/elsewhere")
    answers = iter([{"conversationId": "bad id", "revision": 1}, {"conversationId": "c", "revision": -1},
                    {"conversationId": "c", "revision": True}, {"conversationId": None, "revision": 0}])
    driver = PyWebViewDriver(SimpleNamespace(), read_buddy_target=lambda: next(answers))
    bridge, _ = _buddy_bridge("http://localhost:8080/app-v2/buddy-overlay", driver)
    proof = bridge._bind_loaded_document()
    bridge.native_client_dispatch(proof, "discover", {"attestation": "server_attestation"})
    results = [bridge.native_client_dispatch(proof, "buddy_follow", {})["status"] for _ in range(4)]
    assert results == ["unavailable", "unavailable", "unavailable", "ok"]


def test_a_fresh_attestation_renews_the_document_lease_before_it_lapses() -> None:
    """Long-lived windows (the main window, the desktop Buddy) kept their
    bridge for only 30 minutes; a fresh attestation renews it (B99)."""
    state = {"clock": 100.0}
    exchanged: list[str] = []

    def authenticate(attestation, _context):
        if not attestation.startswith("attest-") or attestation in exchanged:
            return None  # one-shot and unknown attestations are refused
        exchanged.append(attestation)
        return NativeDocumentAuthority("session", "policy", "grant-" + attestation)

    bridge = NativeClientBridge(
        instance_id="instance", window_id="window", origin="http://localhost:8080",
        current_url=lambda: "http://localhost:8080/app-v2/", driver=Driver(),
        authenticate_document=authenticate, authorize_document=lambda _a, _c: True,
        clock=lambda: state["clock"])
    proof = bridge._bind_loaded_document()
    assert bridge.native_client_dispatch(proof, "discover", {"attestation": "attest-1"})["status"] == "ok"
    # Re-sending the exchanged attestation is only a discovery.
    assert bridge.native_client_dispatch(proof, "discover", {"attestation": "attest-1"})["status"] == "ok"
    assert exchanged == ["attest-1"]
    state["clock"] += 1700
    # A refused renewal keeps the current lease, and says it was refused: it
    # used to answer "ok", so the window believed it renewed (B231).
    assert bridge.native_client_dispatch(proof, "discover", {"attestation": "bogus"}) == {
        "status": "unavailable", "reason": "native_renewal_refused"}
    assert bridge.native_client_dispatch(proof, "clipboard_read", {})["status"] == "ok"
    assert bridge.native_client_dispatch(proof, "discover", {"attestation": "attest-2"})["status"] == "ok"
    state["clock"] += 1700  # past the first lease, inside the renewed one
    assert bridge.native_client_dispatch(proof, "clipboard_read", {})["status"] == "ok"
    state["clock"] += 200  # the renewed lease lapses too
    assert bridge.native_client_dispatch(proof, "clipboard_read", {}) == {
        "status": "unavailable", "reason": "native_proof_required"}
    # A lapsed document cannot renew itself; only a new binding (a reload,
    # or the host binding the document again) gives it a new proof.
    assert bridge.native_client_dispatch(proof, "discover", {"attestation": "attest-3"})["status"] == "unavailable"
    assert "attest-3" not in exchanged


class _Event:
    def __init__(self) -> None:
        self.handlers: list[Callable[..., object]] = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def fire(self) -> None:
        for handler in self.handlers:
            handler()


class _ShellWindow:
    """A pywebview window: its URL, events, exposed functions and injected scripts."""

    def __init__(self, url: str) -> None:
        self.uid = "window"
        self.url = url
        self.events = SimpleNamespace(before_load=_Event(), closed=_Event(), loaded=_Event())
        self.exposed: dict[str, Callable[..., dict]] = {}
        self.scripts: list[str] = []

    def get_current_url(self) -> str:
        return self.url

    def expose(self, *functions) -> None:
        for function in functions:
            self.exposed[function.__name__] = function

    def evaluate_js(self, script: str) -> None:
        self.scripts.append(script)

    def proof(self) -> dict:
        import json
        return json.loads(self.scripts[-1].split("const proof = ", 1)[1].split("; ", 1)[0])


def test_a_window_whose_lease_lapsed_is_bound_again_only_at_the_shell() -> None:
    """A main window whose lease lapsed (the computer slept past it) stayed
    without desktop features until Row-Bot restarted (B231). It asks the host to
    bind it again: exactly what loading the page does (a new epoch and token,
    only while it shows the app), so no more than a reload, and without a fresh
    attestation it still has no authority."""
    exchanged: list[str] = []

    def authenticate(attestation, _context):
        if attestation in exchanged:
            return None
        exchanged.append(attestation)
        return NativeDocumentAuthority("session", "policy", "grant-" + attestation)

    window = _ShellWindow("http://localhost:8080/app-v2/conversations/c-1")
    driver = Driver()
    bridge = attach_native_client(window, instance_id="instance", origin="http://localhost:8080", driver=driver,
                                  authenticate_document=authenticate, authorize_document=lambda _a, _c: True)
    rebind = window.exposed["native_client_rebind"]
    window.events.loaded.fire()
    first = window.proof()
    dispatch = window.exposed["native_client_dispatch"]
    assert dispatch(first, "discover", {"attestation": "attest-1"})["status"] == "ok"
    bridge._invalidate()  # the lease lapsed
    assert dispatch(first, "clipboard_read", {}) == {"status": "unavailable", "reason": "native_proof_required"}

    # Away from the app there is nothing to bind.
    window.url = "http://localhost:8080/legacy"
    assert rebind() == {"status": "unavailable", "reason": "native_proof_required"}
    assert len(window.scripts) == 1

    window.url = "http://localhost:8080/app-v2/conversations/c-1"
    assert rebind() == {"status": "ok"}
    second = window.proof()
    assert second["epoch"] > first["epoch"] and second["token"] != first["token"]
    assert "row-bot-native-ready" in window.scripts[-1]
    assert dispatch(first, "clipboard_read", {}) == {"status": "unavailable", "reason": "native_proof_required"}
    # A new binding has no authority until it exchanges a fresh attestation.
    assert dispatch(second, "clipboard_read", {}) == {
        "status": "unavailable", "reason": "native_authentication_required"}
    assert dispatch(second, "discover", {"attestation": "attest-1"}) == {
        "status": "unavailable", "reason": "native_authentication_required"}
    assert dispatch(second, "discover", {"attestation": "attest-2"})["status"] == "ok"
    assert dispatch(second, "clipboard_read", {})["status"] == "ok"
    # Binding a live document again retires its current proof.
    assert rebind() == {"status": "ok"}
    assert dispatch(second, "clipboard_read", {}) == {"status": "unavailable", "reason": "native_proof_required"}
    assert driver.calls == ["clipboard_read"]


def test_the_desktop_buddy_is_bound_again_only_at_its_own_document() -> None:
    window = _ShellWindow("http://localhost:8080/app-v2/")
    attach_native_client(window, instance_id="instance", origin="http://localhost:8080", driver=Driver(),
                         authenticate_document=lambda _a, _c: None, authorize_document=lambda _a, _c: False,
                         shell_path="/app-v2/buddy-overlay")
    assert window.exposed["native_client_rebind"]() == {"status": "unavailable", "reason": "native_proof_required"}
    assert window.scripts == []
    window.url = "http://localhost:8080/app-v2/buddy-overlay"
    assert window.exposed["native_client_rebind"]() == {"status": "ok"}
    assert "__ROW_BOT_NATIVE_CLIENT__" in window.scripts[-1]


def test_a_lapsed_server_grant_is_replaced_by_a_fresh_attestation() -> None:
    state = {"clock": 100.0, "granted": set()}

    def authenticate(attestation, _context):
        state["granted"].add("grant-" + attestation)
        return NativeDocumentAuthority("session", "policy", "grant-" + attestation)

    bridge = NativeClientBridge(
        instance_id="instance", window_id="window", origin="http://localhost:8080",
        current_url=lambda: "http://localhost:8080/app-v2/", driver=Driver(),
        authenticate_document=authenticate,
        authorize_document=lambda authority, _c: authority.authority_grant in state["granted"],
        clock=lambda: state["clock"])
    proof = bridge._bind_loaded_document()
    assert bridge.native_client_dispatch(proof, "discover", {"attestation": "attest-1"})["status"] == "ok"
    state["granted"].clear()  # the server grant expired (e.g. the machine slept)
    assert bridge.native_client_dispatch(proof, "clipboard_read", {})["status"] == "unavailable"
    assert bridge.native_client_dispatch(proof, "discover", {"attestation": "attest-2"})["status"] == "ok"
    assert bridge.native_client_dispatch(proof, "clipboard_read", {})["status"] == "ok"


def test_a_refused_grant_asks_for_a_fresh_attestation_only_before_any_effect() -> None:
    """A policy change (an MCP server connecting after start-up) refused every
    grant, and the window could not tell that from a lost document (B102)."""
    state = {"granted": set(), "url": "http://localhost:8080/app-v2/"}

    def authenticate(attestation, _context):
        state["granted"].add("grant-" + attestation)
        return NativeDocumentAuthority("session", "policy", "grant-" + attestation)

    driver = Driver()
    bridge = NativeClientBridge(
        instance_id="instance", window_id="window", origin="http://localhost:8080",
        current_url=lambda: state["url"], driver=driver,
        authenticate_document=authenticate,
        authorize_document=lambda authority, _c: authority.authority_grant in state["granted"])
    proof = bridge._bind_loaded_document()
    assert bridge.native_client_dispatch(proof, "discover", {"attestation": "attest-1"})["status"] == "ok"
    state["granted"].clear()
    for operation, payload in [("clipboard_read", {}), ("clipboard_write", {"text": "fixture"}),
                               ("select_file", _picker_payload()), ("open_external", {"url": "https://example.com/"})]:
        assert bridge.native_client_dispatch(proof, operation, payload) == {
            "status": "unavailable", "reason": "native_authentication_required"}
    assert driver.calls == []
    # Without a fresh attestation nothing is granted.
    assert bridge.native_client_dispatch(proof, "discover", {}) == {
        "status": "unavailable", "reason": "native_authentication_required"}
    assert bridge.native_client_dispatch(proof, "discover", {"attestation": "attest-2"})["status"] == "ok"
    assert bridge.native_client_dispatch(proof, "clipboard_read", {})["status"] == "ok"

    # A grant refused after the effect ran is not a retry signal.
    def revoke_during(text):
        state["granted"].clear()
        return True
    driver.clipboard_write = revoke_during
    assert bridge.native_client_dispatch(proof, "clipboard_write", {"text": "fixture"}) == {
        "status": "unavailable", "reason": "native_proof_required"}

    # A document that navigated away cannot re-attest.
    state["url"] = "http://localhost:8080/legacy"
    assert bridge.native_client_dispatch(proof, "clipboard_read", {}) == {
        "status": "unavailable", "reason": "native_proof_required"}
    state["url"] = "http://localhost:8080/app-v2/"
    assert bridge.native_client_dispatch(proof, "discover", {"attestation": "attest-3"}) == {
        "status": "unavailable", "reason": "native_proof_required"}
    assert "grant-attest-3" not in state["granted"]


def test_a_backup_to_restore_is_looked_for_in_the_backups_folder(native, tmp_path, monkeypatch) -> None:
    """U13: the picker opens where Row-Bot saves backups, not wherever the system's last dialog was."""
    bridge, proof, driver, _, registered = native
    (tmp_path / "Backups").mkdir()
    monkeypatch.setattr("row_bot.application.conversation_creation.configured_workspace_root", lambda: tmp_path)
    restore = _picker_payload(intent="restore_backup", conversationId=None, destination="data-restore")
    assert bridge.native_client_dispatch(proof, "select_file", restore)["status"] == "ok"
    assert bridge.native_client_dispatch(proof, "select_file", _picker_payload())["status"] == "ok"
    assert driver.calls == [f"select:file in {tmp_path / 'Backups'}", "select:file"]
