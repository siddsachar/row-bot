from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest


class MemoryKeyring:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, account: str) -> str | None:
        if self.fail:
            raise RuntimeError("keyring unavailable")
        return self.values.get((service, account))

    def set_password(self, service: str, account: str, value: str) -> None:
        if self.fail:
            raise RuntimeError("keyring unavailable")
        self.values[(service, account)] = value

    def delete_password(self, service: str, account: str) -> None:
        if self.fail:
            raise RuntimeError("keyring unavailable")
        self.values.pop((service, account), None)


@pytest.fixture
def plugin_modules_at(monkeypatch: pytest.MonkeyPatch, reload_for_data_dir) -> Iterator[object]:
    """``modules_at(data_dir)``: the plugin modules bound to that data folder (one folder per test)."""
    import row_bot.secret_store as secret_store
    from row_bot.plugins import devtools, installer, loader, marketplace, registry, state, webhooks  # noqa: F401

    names = ("state", "registry", "loader", "installer", "marketplace", "devtools", "webhooks")
    bound: list[dict[str, object]] = []

    def modules_at(data_dir: Path) -> dict[str, object]:
        monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data_dir))
        secret_store._set_backend_for_tests(MemoryKeyring())
        modules = dict(zip(names, reload_for_data_dir(data_dir, *("row_bot.plugins." + name for name in names))))
        for name in ("registry", "state", "loader", "marketplace", "webhooks"):
            modules[name]._reset()
        bound.append(modules)
        return modules

    try:
        yield modules_at
    finally:
        for modules in bound:
            for name in ("registry", "state", "loader", "marketplace", "webhooks"):
                modules[name]._reset()
        if bound:
            secret_store._set_backend_for_tests(None)


@pytest.fixture
def plugin_modules(tmp_path: Path, plugin_modules_at) -> dict[str, object]:
    return plugin_modules_at(tmp_path / "data")


def manifest_payload(plugin_id: str = "sample-plugin", **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema_version": 2,
        "id": plugin_id,
        "name": plugin_id.replace("-", " ").title(),
        "version": "1.0.0",
        "min_row_bot_version": "0.0.0",
        "author": {"name": "Tester", "github": "tester"},
        "description": "A deterministic test plugin.",
        "provides": {
            "native_tools": [
                {
                    "id": "sample_tool",
                    "entrypoint": "plugin_main.py",
                    "name": "Sample Tool",
                }
            ],
            "mcp_servers": [],
            "channels": [],
            "skills": [],
        },
        "permissions": [],
        "settings": {},
        "secrets": {},
        "auth": {},
        "health_checks": [],
    }
    payload.update(overrides)
    return payload


def accept_child(state, plugin_id: str, server_key: str) -> None:
    """The person turned a package's server on with its tools accepted, as Apps' access step does."""
    data = json.loads(state._STATE_PATH.read_text(encoding="utf-8")) if state._STATE_PATH.exists() else {}
    data.setdefault(plugin_id, {}).setdefault("mcp", {})[server_key] = {"enabled": True, "tools": {"catalog": {}}}
    state._STATE_PATH.write_text(json.dumps(data), encoding="utf-8")
    state.reload()


def write_plugin(
    root: Path,
    plugin_id: str = "sample-plugin",
    *,
    manifest: dict[str, object] | None = None,
    main: str | None = None,
    skill: str | None = None,
) -> Path:
    plugin_dir = root / plugin_id
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest or manifest_payload(plugin_id)),
        encoding="utf-8",
    )
    (plugin_dir / "plugin_main.py").write_text(
        main
        or (
            "from plugins.api import PluginTool\n\n"
            "class SampleTool(PluginTool):\n"
            "    @property\n"
            "    def name(self): return 'sample_tool'\n"
            "    @property\n"
            "    def display_name(self): return 'Sample Tool'\n"
            "    @property\n"
            "    def description(self): return 'A deterministic plugin tool'\n"
            "    def execute(self, query: str) -> str:\n"
            "        return f'sample:{query}'\n\n"
            "def register(api):\n"
            "    api.register_tool(SampleTool(api))\n"
        ),
        encoding="utf-8",
    )
    if skill is not None:
        skill_dir = plugin_dir / "skills" / "sample_skill"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(skill, encoding="utf-8")
    return plugin_dir


def prepare_worker_environment(modules: dict[str, object], plugin_dir: Path) -> Path:
    """Explicit synthetic ready-generation fixture; no pip/dependency/network IO."""
    import venv
    from uuid import uuid4
    from row_bot.plugins.manifest import parse_manifest
    from row_bot.plugins.worker import prepared_worker

    installer, state, devtools = (modules[key] for key in ("installer", "state", "devtools"))
    plugin_id = parse_manifest(plugin_dir).id
    enabled = state.is_plugin_enabled(plugin_id)
    if plugin_dir.resolve() != (installer.PLUGINS_DIR / plugin_id).resolve():
        if devtools.iter_linked_plugin_dirs().get(plugin_id) != plugin_dir.resolve():
            assert devtools.link_plugin(plugin_dir).ok
            if enabled:
                state.set_plugin_enabled(plugin_id, True)
    try:
        return prepared_worker(plugin_id, plugin_dir).environment
    except RuntimeError:
        pass
    operation = str(uuid4())
    environment = installer._generation_path(plugin_id, operation, create=True)
    venv.EnvBuilder(with_pip=False, symlinks=False).create(environment)
    from row_bot.plugins.sandbox import _normalise_created_environment
    _normalise_created_environment(environment)
    old = state.get_plugin_environment_state(plugin_id)
    updated = {**old, "active_operation_id": operation,
        "operations": {**old.get("operations", {}), operation: {
            "stage": "ready", "plugin_revision": installer.get_plugin_source_revision(plugin_id),
            "environment_revision": installer._tree_revision(environment, source=False)}}}
    state.set_plugin_environment_state(plugin_id, updated, expected=old)
    return environment
