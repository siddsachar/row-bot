"""Focused tests for Row-Bot's MCP client foundation.

These tests avoid network dependence. They validate the core invariants that
keep MCP from breaking Row-Bot when config, dependencies, directories, or local
stdio servers are unavailable.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
import pytest

from row_bot.agent_budget import new_execution_budget


pytestmark = pytest.mark.platform

# Playwright's Chromium on macOS is a Chrome for Testing build.
MAC_CHROME = Path("Google Chrome for Testing.app", "Contents", "MacOS", "Google Chrome for Testing")


class McpClientFoundationTests(unittest.TestCase):
    def setUp(self) -> None:
        # macOS exposes its temp root through /var -> /private/var. The
        # ownership guard intentionally rejects symlinked path components.
        self._tmp = tempfile.TemporaryDirectory(
            dir=Path(tempfile.gettempdir()).resolve()
        )
        # The conversation store is shared by every later test on this worker:
        # bind it to the session's data folder before pointing ROW_BOT_DATA_DIR
        # at this test's, and leave its connection open.
        import row_bot.threads  # noqa: F401

        self._old_data_dir = os.environ.get("ROW_BOT_DATA_DIR")
        os.environ["ROW_BOT_DATA_DIR"] = self._tmp.name
        from row_bot import tasks
        database = patch.object(tasks, "_DB_PATH", str(Path(self._tmp.name) / "tasks.db"))
        database.start()
        self.addCleanup(database.stop)

    def tearDown(self) -> None:
        try:
            import row_bot.mcp_client.runtime as runtime
            runtime.shutdown()
        except Exception:
            pass
        if self._old_data_dir is None:
            os.environ.pop("ROW_BOT_DATA_DIR", None)
        else:
            os.environ["ROW_BOT_DATA_DIR"] = self._old_data_dir
        self._tmp.cleanup()

    @pytest.fixture(autouse=True)
    def _module_reloads(self, reload_for_data_dir):
        # Modules reloaded under this test's folder get their namespaces back afterwards.
        self._reload_modules = reload_for_data_dir

    def _reload(self, module):
        return self._reload_modules(None, module.__name__)[0]

    def _reload_config(self):
        import row_bot.mcp_client.config as cfg
        return self._reload(cfg)

    def test_bad_config_degrades_to_empty_disabled_config(self) -> None:
        cfg = self._reload_config()
        Path(self._tmp.name, "mcp_servers.json").write_text("{bad json", encoding="utf-8")
        loaded = cfg.load_config()
        self.assertFalse(loaded["enabled"])
        self.assertEqual(loaded["servers"], {})

    def test_a_cold_read_during_a_save_waits_it_out_instead_of_reading_no_apps(self) -> None:
        """B409: Windows refuses the open while a save replaces the file; the first read is never locked."""
        cfg = self._reload_config()
        Path(self._tmp.name, "mcp_servers.json").write_text(
            '{"enabled": true, "servers": {"notes": {"transport": "stdio", "command": "notes-server"}}}',
            encoding="utf-8")
        real_open, refused = open, []

        def busy_once(path, *args, **kwargs):
            if Path(path) == cfg.CONFIG_PATH and not refused:
                refused.append(path)
                raise PermissionError("being replaced")
            return real_open(path, *args, **kwargs)

        with patch("builtins.open", busy_once), patch.object(cfg.time, "sleep"):
            loaded = cfg.load_config()
        self.assertEqual(len(refused), 1)
        self.assertTrue(loaded["enabled"])
        self.assertIn("notes", loaded["servers"])

    def test_config_save_clears_packaged_agent_cache(self) -> None:
        cfg = self._reload_config()
        clear_cache = Mock()
        packaged_agent = SimpleNamespace(clear_agent_cache=clear_cache)

        with patch.dict(sys.modules, {"row_bot.agent": packaged_agent}):
            cfg.save_config(cfg.load_config())

        clear_cache.assert_called_once_with()

    def test_tool_discovery_clears_agent_cache(self) -> None:
        import row_bot.mcp_client.runtime as runtime

        async def list_tools():
            return SimpleNamespace(tools=[])

        server = runtime.McpServerRuntime("demo", {"connect_timeout": 1})
        server.session = SimpleNamespace(list_tools=list_tools)

        with patch.object(runtime.mcp_config, "clear_agent_cache_if_loaded") as clear_cache:
            asyncio.run(server._discover_tools())

        clear_cache.assert_called_once_with()

    def test_destructive_detection_uses_annotations_and_names(self) -> None:
        import row_bot.mcp_client.runtime as runtime
        from row_bot.mcp_client.safety import classify_tool_effect, is_destructive_tool, prefixed_tool_name

        self.assertTrue(is_destructive_tool("delete_file"))
        self.assertFalse(is_destructive_tool("search_messages"))
        readonly_tool = SimpleNamespace(annotations=SimpleNamespace(readOnlyHint=True, destructiveHint=False))
        # A routine change is not high impact, but a read-only hint never makes it read-only: it still asks first.
        self.assertFalse(is_destructive_tool("update_index", tool_obj=readonly_tool))
        self.assertEqual(classify_tool_effect("update_index", tool_obj=readonly_tool), "mutation")
        update_index = SimpleNamespace(name="update_index", description="", inputSchema={},
                                       annotations=readonly_tool.annotations)
        normalized = runtime._normalize_tools("demo", {"enabled": True, "tools": {}}, [update_index])["update_index"]
        self.assertTrue(normalized.requires_approval)
        self.assertTrue(normalized.enabled)
        self.assertFalse(is_destructive_tool("search_messages", tool_obj=readonly_tool))
        destructive_tool = SimpleNamespace(annotations={"destructiveHint": True})
        self.assertTrue(is_destructive_tool("lookup", tool_obj=destructive_tool))
        for name, description in (
            ("browser_click", "Perform click on a web page"),
            ("browser_navigate", "Navigate to a URL"),
            ("browser_fill_form", "Fill multiple form fields"),
        ):
            with self.subTest(tool=name):
                self.assertTrue(is_destructive_tool(name, description, destructive_tool))
                self.assertFalse(is_destructive_tool(name, description, readonly_tool))
        contradictory = SimpleNamespace(annotations={"readOnlyHint": True, "destructiveHint": True})
        self.assertTrue(is_destructive_tool("lookup", tool_obj=contradictory))
        self.assertTrue(is_destructive_tool("browser_evaluate", "Evaluate JavaScript expression on page or element", destructive_tool))
        self.assertTrue(is_destructive_tool("browser_run_code", "Run Playwright code snippet", destructive_tool))
        self.assertTrue(is_destructive_tool("browser_file_upload", "Upload one or multiple files", destructive_tool))
        self.assertEqual(prefixed_tool_name("My Server", "Delete File"), "mcp_my_server_delete_file")

    def test_recommended_catalog_excludes_memory_and_marks_overlaps(self) -> None:
        import row_bot.mcp_client.marketplace as marketplace
        self._reload(marketplace)
        from row_bot.mcp_client.conflicts import conflicts_for_entry

        recommended = [entry for entry in marketplace.CURATED_STARTER_CATALOG if entry.recommended]
        self.assertGreaterEqual(len(recommended), 10)
        self.assertFalse(any("memory" in entry.name.lower() for entry in recommended))

        playwright = next(entry for entry in recommended if entry.id == "microsoft-playwright")
        self.assertIn("browser", playwright.overlaps_native)
        conflicts = conflicts_for_entry(playwright)
        self.assertEqual([conflict.capability for conflict in conflicts], ["browser"])

    def test_xquik_catalog_entry_is_disabled_high_risk_and_approval_gated(self) -> None:
        import row_bot.mcp_client.marketplace as marketplace
        self._reload(marketplace)
        from row_bot.mcp_client.conflicts import conflicts_for_entry, overlap_note
        from row_bot.mcp_client.safety import is_destructive_tool

        xquik = next(entry for entry in marketplace.CURATED_STARTER_CATALOG if entry.id == "xquik-mcp")
        self.assertFalse(xquik.recommended)
        self.assertTrue(xquik.requires_auth)
        self.assertEqual(xquik.risk_level, "high")
        self.assertEqual(xquik.action_scope, "destructive_possible")
        self.assertEqual(xquik.transport, "streamable_http")
        self.assertEqual(xquik.install["url"], "https://xquik.com/mcp")
        self.assertEqual([conflict.capability for conflict in conflicts_for_entry(xquik)], ["x"])

        xquik_config = marketplace.entry_to_server_config(xquik)
        self.assertFalse(xquik_config["enabled"])
        self.assertEqual(xquik_config["headers"], {"x-api-key": "{x_api_key}"})  # Asked for, never saved here.
        self.assertEqual([(i["key"], i["secret"]) for i in xquik_config["inputs"]], [("x_api_key", True)])
        self.assertEqual(overlap_note("xquik", xquik_config), "Row-Bot also has its own X tools.")

        executor_description = "Execute API calls against your Xquik account."
        self.assertTrue(is_destructive_tool("xquik", executor_description))

    def test_marketplace_import_preserves_trust_risk_and_overlap_metadata(self) -> None:
        import row_bot.mcp_client.marketplace as marketplace
        self._reload(marketplace)

        playwright = next(entry for entry in marketplace.CURATED_STARTER_CATALOG if entry.id == "microsoft-playwright")
        cfg = marketplace.entry_to_server_config(playwright)
        source = cfg["source"]
        self.assertFalse(cfg["enabled"])
        self.assertTrue(source["not_verified_by_row_bot"])
        self.assertEqual(source["trust_tier"], "official_vendor")
        self.assertEqual(source["risk_level"], "medium")
        self.assertEqual(source["overlaps_native"], ["browser"])
        self.assertEqual(source["conflicts"][0]["capability"], "browser")

    def test_an_overlap_with_row_bot_is_only_a_note(self) -> None:
        from row_bot.mcp_client.conflicts import conflicts_for_server, overlap_note

        overlap_cfg = {
            "name": "playwright",
            "source": {"overlaps_native": ["browser"], "risk_level": "medium"},
        }
        self.assertEqual(overlap_note("playwright", overlap_cfg), "Row-Bot also has its own Browser tools.")
        self.assertEqual(conflicts_for_server("playwright", overlap_cfg)[0].capability, "browser")

        high_risk_cfg = {"name": "stripe", "source": {"risk_level": "high"}}
        self.assertEqual(overlap_note("stripe", high_risk_cfg), "")
        web_search_overlap_cfg = {"name": "context7", "source": {"overlaps_native": ["web_search"], "risk_level": "low"}}
        self.assertEqual(overlap_note("context7", web_search_overlap_cfg), "Row-Bot also has its own Web Search tools.")

    def test_probe_server_normalizes_cancelled_and_timed_out_handshakes(self) -> None:
        import concurrent.futures
        import row_bot.mcp_client.runtime as runtime

        def cancelled_schedule(coro):
            coro.close()
            future: concurrent.futures.Future = concurrent.futures.Future()
            future.cancel()
            return future

        with patch.object(runtime, "sdk_available", return_value=True), patch.object(
            runtime, "_schedule", side_effect=cancelled_schedule
        ):
            cancelled = runtime.probe_server("remote", {"connect_timeout": 1})

        self.assertFalse(cancelled["ok"])
        self.assertEqual(cancelled["tools"], [])
        self.assertIn("ended before", cancelled["error"])

        class TimedOutFuture:
            cancelled = False

            def result(self, *, timeout):
                raise concurrent.futures.TimeoutError

            def cancel(self):
                self.cancelled = True

        timed_out_future = TimedOutFuture()

        def timed_out_schedule(coro):
            coro.close()
            return timed_out_future

        with patch.object(runtime, "sdk_available", return_value=True), patch.object(
            runtime, "_schedule", side_effect=timed_out_schedule
        ):
            timed_out = runtime.probe_server("remote", {"connect_timeout": 1}, timeout=2)

        self.assertFalse(timed_out["ok"])
        self.assertEqual(timed_out["tools"], [])
        self.assertEqual(timed_out["error"], "MCP connection timed out after 2 seconds.")
        self.assertTrue(timed_out_future.cancelled)

    def test_result_normalization_truncates_and_marks_errors(self) -> None:
        from row_bot.mcp_client.results import normalize_call_result

        result = SimpleNamespace(
            content=[SimpleNamespace(text="abcdef")],
            structuredContent={"ok": True},
            isError=True,
        )
        text = normalize_call_result(result, output_limit=20)
        self.assertTrue(text.startswith("MCP tool error:"))
        self.assertIn("Truncated MCP output", text)

    def test_mcp_array_schema_is_classified_for_provider_compatibility(self) -> None:
        import row_bot.mcp_client.runtime as runtime
        from langchain_core.tools import StructuredTool
        from row_bot.providers.models import TransportMode
        from row_bot.providers.tool_schema import apply_tool_schema_compatibility

        tool_info = runtime.McpToolInfo(
            server_name="playwright",
            name="browser_fill_form",
            prefixed_name="mcp_playwright_browser_fill_form",
            description="Fill multiple form fields.",
            input_schema={
                "type": "object",
                "properties": {
                    "fields": {
                        "type": "array",
                        "description": "Fields to fill.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "value": {"type": "string"},
                            },
                        },
                    },
                    "modifiers": {"type": "array", "items": {"type": "string"}},
                    "values": {"type": "array"},
                },
            },
            destructive=False,
            requires_approval=False,
            enabled=True,
        )
        schema = runtime._schema_to_model(tool_info).model_json_schema()
        properties = schema["properties"]
        self.assertEqual(properties["fields"]["type"], "array")
        self.assertIn("items", properties["fields"])
        self.assertIn("items", properties["modifiers"])
        self.assertEqual(properties["values"]["items"], {})

        dynamic_tool = StructuredTool.from_function(
            func=lambda **kwargs: str(kwargs),
            name=tool_info.prefixed_name,
            description=tool_info.description,
            args_schema=runtime._schema_to_model(tool_info),
        )
        valid_tool = StructuredTool.from_function(
            func=lambda query="": query,
            name="valid_builtin",
            description="Valid control tool.",
        )
        google_result = apply_tool_schema_compatibility(
            [valid_tool, dynamic_tool],
            TransportMode.GOOGLE_GENAI,
        )
        openai_result = apply_tool_schema_compatibility([dynamic_tool], TransportMode.OPENAI_CHAT)

        self.assertEqual(google_result.rejected_tool_names, (tool_info.prefixed_name,))
        self.assertEqual(google_result.tools, (valid_tool,))
        self.assertEqual(openai_result.tools, (dynamic_tool,))

    def test_stdio_command_resolution_handles_missing_launchers(self) -> None:
        self._reload_config()
        import row_bot.mcp_client.requirements as requirements
        requirements = self._reload(requirements)
        import row_bot.mcp_client.runtime as runtime
        runtime = self._reload(runtime)

        command_name = "fake-mcp"
        executable_name = "fake-mcp.cmd" if os.name == "nt" else "fake-mcp"
        executable = Path(self._tmp.name, executable_name)
        executable.write_text("@echo off\n" if os.name == "nt" else "#!/bin/sh\n", encoding="utf-8")
        executable.chmod(0o755)

        resolved, _env, downloaded = runtime._resolve_stdio_command(command_name, {"PATH": self._tmp.name})
        self.assertFalse(downloaded)
        self.assertEqual(Path(resolved).name.lower(), executable_name.lower())

        with self.assertRaises(runtime.McpStdioCommandNotFound) as caught:
            runtime._resolve_stdio_command("npx", {"PATH": ""})
        self.assertIn("MCP stdio command 'npx' was not found on PATH", str(caught.exception))
        self.assertIn("Node.js LTS is required", str(caught.exception))

        managed_bin = Path(self._tmp.name, "runtimes", "node", "bin")
        managed_bin.mkdir(parents=True)
        managed_npx = managed_bin / ("npx.cmd" if os.name == "nt" else "npx")
        managed_npx.write_text("@echo off\n" if os.name == "nt" else "#!/bin/sh\n", encoding="utf-8")
        managed_npx.chmod(0o755)
        requirements._write_manifest("node", {"version": "test", "bin_dir": str(managed_bin), "root": str(managed_bin)})

        env = {"PATH": "", "SERVER_OWN": "kept"}
        resolved, found_with, downloaded = runtime._resolve_stdio_command("npx", env)
        self.assertTrue(downloaded)
        self.assertEqual(env, {"PATH": "", "SERVER_OWN": "kept"})
        self.assertEqual(found_with["SERVER_OWN"], "kept")
        self.assertEqual(Path(resolved).name.lower(), managed_npx.name.lower())
        self.assertIn(str(managed_bin), found_with["PATH"])

    def test_runtime_requirements_infer_non_curated_and_install_known_runtimes(self) -> None:
        self._reload_config()
        import row_bot.mcp_client.requirements as requirements
        requirements = self._reload(requirements)

        server_cfg = {"transport": "stdio", "command": "npx", "args": ["-y", "unknown-server"]}
        checks = requirements.check_server_requirements(server_cfg, {"PATH": ""})
        self.assertEqual(len(checks), 1)
        self.assertEqual(checks[0].requirement.id, "node")
        self.assertTrue(checks[0].installable)
        self.assertEqual(checks[0].missing_commands, ("npx",))

        docker_cfg = {"transport": "stdio", "command": "docker", "args": ["run", "example"]}
        docker_check = requirements.check_server_requirements(docker_cfg, {"PATH": ""})[0]
        self.assertEqual(docker_check.requirement.id, "docker")
        self.assertFalse(docker_check.installable)
        self.assertIn("Docker Desktop", docker_check.message)

        with patch.object(requirements, "_install_node", return_value=requirements.RuntimeInstallResult(True, "node", "installed", "bin", "v-test")) as installer:
            result = requirements.install_managed_runtime("node")
        self.assertTrue(result.ok)
        self.assertEqual(result.runtime_id, "node")
        installer.assert_called_once()

        manual = requirements.install_managed_runtime("docker")
        self.assertFalse(manual.ok)
        self.assertIn("manually", manual.message)

        playwright_cfg = {"transport": "stdio", "command": "npx", "args": ["-y", "@playwright/mcp"]}
        playwright_checks = requirements.check_server_requirements(playwright_cfg, {"PATH": ""})
        self.assertEqual([check.requirement.id for check in playwright_checks], ["node", "playwright-chrome"])
        self.assertTrue(playwright_checks[1].installable)

        from row_bot.browser import runtime as browser_runtime

        contract = browser_runtime.installed_playwright_contract()

        def _fake_browser_install(command, *, env, cwd):
            browsers = Path(env["PLAYWRIGHT_BROWSERS_PATH"])
            if os.name == "nt":
                executable = browsers / f"chromium-{contract.chromium_revision}" / "chrome-win" / "chrome.exe"
            elif requirements.platform.system().lower() == "darwin":
                executable = browsers / f"chromium-{contract.chromium_revision}" / "chrome-mac-arm64" / MAC_CHROME
            else:
                executable = browsers / f"chromium-{contract.chromium_revision}" / "chrome-linux" / "chrome"
            executable.parent.mkdir(parents=True, exist_ok=True)
            executable.write_text("ok", encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, stdout="installed", stderr="")

        installed = browser_runtime.install_managed_browser_runtime(
            runner=_fake_browser_install,
            smoke_validator=lambda executable, browsers: None,
        )
        self.assertTrue(installed.ok)
        browsers_dir = Path(installed.browsers_dir)
        browser_exe = Path(installed.executable_path)
        original_process_env = {
            "PLAYWRIGHT_BROWSERS_PATH": os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
            "PLAYWRIGHT_MCP_EXECUTABLE_PATH": os.environ.get("PLAYWRIGHT_MCP_EXECUTABLE_PATH"),
        }
        base_env = {"PATH": ""}
        env = requirements.apply_managed_runtime_env(playwright_cfg, base_env)
        self.assertEqual(env["PLAYWRIGHT_BROWSERS_PATH"], str(browsers_dir))
        self.assertEqual(env["PLAYWRIGHT_MCP_EXECUTABLE_PATH"], str(browser_exe))
        # Its profile and page snapshots stay in the data folder, not the user's AppData or the working folder.
        for name in ("PLAYWRIGHT_MCP_USER_DATA_DIR", "PLAYWRIGHT_MCP_OUTPUT_DIR"):
            self.assertTrue(Path(env[name]).is_relative_to(requirements.DATA_DIR), name)
        self.assertEqual(
            requirements.apply_managed_runtime_env(playwright_cfg, {"PLAYWRIGHT_MCP_USER_DATA_DIR": "chosen"})[
                "PLAYWRIGHT_MCP_USER_DATA_DIR"],
            "chosen",
        )
        self.assertNotIn("PLAYWRIGHT_BROWSERS_PATH", base_env)
        self.assertNotIn("PLAYWRIGHT_MCP_EXECUTABLE_PATH", base_env)
        self.assertEqual(original_process_env["PLAYWRIGHT_BROWSERS_PATH"], os.environ.get("PLAYWRIGHT_BROWSERS_PATH"))
        self.assertEqual(original_process_env["PLAYWRIGHT_MCP_EXECUTABLE_PATH"], os.environ.get("PLAYWRIGHT_MCP_EXECUTABLE_PATH"))

        unrelated_cfg = {"transport": "stdio", "command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem"]}
        unrelated_env = requirements.apply_managed_runtime_env(unrelated_cfg, {"PATH": ""})
        self.assertNotIn("PLAYWRIGHT_BROWSERS_PATH", unrelated_env)
        self.assertNotIn("PLAYWRIGHT_MCP_EXECUTABLE_PATH", unrelated_env)
        self.assertNotIn("PLAYWRIGHT_MCP_USER_DATA_DIR", unrelated_env)

        with patch.object(requirements, "_install_playwright_chrome", return_value=requirements.RuntimeInstallResult(True, "playwright-chrome", "installed", str(browsers_dir), "chromium")) as browser_installer:
            browser_result = requirements.install_managed_runtime("playwright-chrome")
        self.assertTrue(browser_result.ok)
        browser_installer.assert_called_once()

    def test_playwright_browser_accepts_image_bundled_environment(self) -> None:
        self._reload_config()
        import row_bot.mcp_client.requirements as requirements
        requirements = self._reload(requirements)

        browsers_dir = Path(self._tmp.name, "image-browsers")
        system = requirements.platform.system().lower()
        if system == "windows":
            browser_exe = browsers_dir / "chromium-1234" / "chrome-win" / "chrome.exe"
        elif system == "darwin":
            browser_exe = browsers_dir / "chromium-1234" / "chrome-mac-arm64" / MAC_CHROME
        else:
            browser_exe = browsers_dir / "chromium-1234" / "chrome-linux" / "chrome"
        browser_exe.parent.mkdir(parents=True)
        browser_exe.write_text("ok", encoding="utf-8")
        env = {
            "PATH": "",
            "PLAYWRIGHT_BROWSERS_PATH": str(browsers_dir),
        }

        requirement = requirements.requirements_for_server(
            {
                "transport": "stdio",
                "command": "npx",
                "args": ["-y", "@playwright/mcp"],
            }
        )[-1]
        check = requirements.check_requirement(requirement, env)

        self.assertTrue(check.available)
        self.assertEqual(check.source, "environment")
        self.assertEqual(
            check.paths["PLAYWRIGHT_MCP_EXECUTABLE_PATH"],
            str(browser_exe),
        )
        self.assertEqual(
            requirements.playwright_browser_executable_path(env),
            str(browser_exe),
        )

    def test_playwright_chrome_install_handles_empty_process_output(self) -> None:
        self._reload_config()
        import row_bot.mcp_client.requirements as requirements
        requirements = self._reload(requirements)

        npx_path = str(Path(self._tmp.name, "npx.cmd" if os.name == "nt" else "npx"))
        completed = subprocess.CompletedProcess([npx_path], 1, stdout=None, stderr=None)
        with patch.object(requirements, "resolve_command", return_value=(npx_path, {}, None)), patch.object(requirements.subprocess, "run", return_value=completed):
            result = requirements.install_managed_runtime("playwright-chrome")

        self.assertFalse(result.ok)
        self.assertIn("candidate failed to install", result.message)
        self.assertNotIn(str(npx_path), result.message)

    def test_playwright_browser_install_uses_user_space_chromium(self) -> None:
        self._reload_config()
        import row_bot.mcp_client.requirements as requirements
        requirements = self._reload(requirements)

        def _fake_run(command, **kwargs):
            browsers_dir = Path(kwargs["env"]["PLAYWRIGHT_BROWSERS_PATH"])
            from row_bot.browser.runtime import installed_playwright_contract

            revision = installed_playwright_contract().chromium_revision
            system = requirements.platform.system().lower()
            if system == "windows":
                browser_exe = browsers_dir / f"chromium-{revision}" / "chrome-win" / "chrome.exe"
            elif system == "darwin":
                browser_exe = browsers_dir / f"chromium-{revision}" / "chrome-mac-arm64" / MAC_CHROME
            else:
                browser_exe = browsers_dir / f"chromium-{revision}" / "chrome-linux" / "chrome"
            browser_exe.parent.mkdir(parents=True, exist_ok=True)
            browser_exe.write_text("ok", encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, stdout="installed", stderr="")

        from row_bot.browser import runtime as browser_runtime

        with patch.object(requirements.subprocess, "run", side_effect=_fake_run) as run_mock, patch.object(browser_runtime, "_default_smoke", return_value=None):
            result = requirements.install_managed_runtime("playwright-chrome")

        self.assertTrue(result.ok)
        self.assertIn("playwright-1.62.0/chromium-1234", result.version)
        run_command = run_mock.call_args.args[0]
        self.assertEqual(run_command, [sys.executable, "-m", "playwright", "install", "chromium"])
        manifest = browser_runtime.read_runtime_manifest()
        self.assertEqual(manifest["browser"], "chromium")
        self.assertEqual(manifest["package_version"], "1.62.0")
        self.assertEqual(manifest["chromium_revision"], "1234")
        self.assertTrue(Path(requirements.playwright_browser_executable_path()).exists())

    @pytest.mark.slow
    def test_stdio_server_discovers_and_calls_dynamic_tool(self) -> None:
        cfg = self._reload_config()
        import row_bot.mcp_client.runtime as runtime

        if not runtime.sdk_available():
            self.skipTest("mcp SDK is not installed")

        server_script = Path(self._tmp.name, "stdio_echo_server.py")
        server_script.write_text(textwrap.dedent("""
            from mcp.server.fastmcp import FastMCP
            from mcp.types import ToolAnnotations

            mcp = FastMCP("Row-Bot Test MCP")


            @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
            def echo(message: str) -> str:
                return f"echo:{message}"


            if __name__ == "__main__":
                mcp.run("stdio")
        """).strip() + "\n", encoding="utf-8")

        next_config = cfg.load_config()
        next_config["enabled"] = True
        next_config["servers"]["local"] = cfg.normalize_server_config("local", {
            "enabled": True,
            "transport": "stdio",
            "command": sys.executable,
            "args": [str(server_script)],
            "connect_timeout": 10,
            "tool_timeout": 10,
        })
        cfg.save_config(next_config)

        runtime.shutdown()
        runtime = self._reload(runtime)
        runtime.discover_enabled_servers()

        deadline = time.monotonic() + 10
        summary = runtime.get_status_summary()
        while time.monotonic() < deadline:
            summary = runtime.get_status_summary()
            if summary["connected_server_count"] == 1 and summary["tool_count"] == 1:
                break
            server_status = summary["servers"].get("local", {})
            if server_status.get("status") in {"failed", "dependency_missing"}:
                self.fail(f"MCP server failed to start: {server_status}")
            time.sleep(0.1)
        else:
            self.fail(f"Timed out waiting for MCP discovery: {summary}")

        tools = {tool.name: tool for tool in runtime.get_langchain_tools()}
        self.assertIn("mcp_local_echo", tools)
        output = tools["mcp_local_echo"].invoke({"message": "hello"})
        self.assertIn("echo:hello", output)
        self.assertIn("STRUCTURED_CONTENT", output)
        self.assertEqual(runtime.get_destructive_tool_names(), set())

    def test_the_approval_level_decides_what_an_apps_access_says_to_ask_about(self) -> None:
        """§3 and A0: a routine change needs approval unless the person chose Full access for the app (or let
        that tool run); a high-impact tool needs it whatever the access. Ask asks the person; Auto shows it to
        the reviewer, saying the app's access asks, and asks the person only when the reviewer does; Full
        autonomy allows it and records that."""
        import row_bot.agent as agent
        import row_bot.approval_review as approval_review
        import row_bot.mcp_client.runtime as mcp_runtime
        from langchain_core.tools import StructuredTool
        from row_bot.approval_review import ReviewVerdict

        interrupt_calls: list[dict] = []
        reviewed: list[tuple[dict, tuple]] = []
        verdict = {"value": ReviewVerdict("ask", "You didn't ask to change notes.")}

        def review(payload, *, risks=(), **_kwargs):
            reviewed.append((payload, tuple(risks)))
            return verdict["value"]

        captured_tools: dict[str, object] = {}
        tools = [{"name": "update_note", "description": "Update a note.", "inputSchema": {"type": "object"}},
                 {"name": "delete_note", "description": "Delete a note for good.", "inputSchema": {"type": "object"}}]

        def _run() -> str:
            return "ran"

        def _make_mcp_parent(tool):
            return SimpleNamespace(as_langchain_tools=lambda: [tool], destructive_tool_names=set())

        def _build_graph_and_call(mode: str, name: str, access: dict, background: bool = True) -> str:
            """The app's access as saved; the agent's own tool for ``name``, called once."""
            captured_tools.clear()
            tool = StructuredTool.from_function(func=_run, name=f"mcp_manual_{name}", description="A note tool.")
            cfg = {"enabled": True, "tools": {"enabled": {"update_note": True, "delete_note": True}, **access}}
            with mcp_runtime._runtime_lock:
                mcp_runtime._catalog["Manual"] = mcp_runtime._normalize_tools("Manual", cfg, tools)

            def _capture_agent(*, tools, **kwargs):
                from langgraph.prebuilt import ToolNode

                self.assertIsInstance(tools, ToolNode)
                captured_tools.update(tools.tools_by_name)
                return SimpleNamespace(tools=tools)

            agent.clear_agent_cache()
            kind_token = agent._current_turn_kind_var.set("workflow" if background else "")
            mode_token = agent._approval_mode_var.set(mode)
            discovery_token = agent._current_external_discovery_active_var.set(False)
            try:
                with patch.object(agent.tool_registry, "get_tool", return_value=_make_mcp_parent(tool)), \
                     patch.object(agent.tool_registry, "get_external_tool_loading_mode", return_value="eager"), \
                     patch.object(agent, "get_llm", return_value=object()), \
                     patch.object(agent, "get_current_model", return_value="test-model"), \
                     patch.object(agent, "get_context_size", return_value=200_000), \
                     patch.object(agent, "_ensure_agent_mode_ready", return_value=SimpleNamespace(
                         provider_id="test",
                         runtime_model="test-model",
                         capability_source="test",
                         confidence="high",
                     )), \
                     patch.object(agent, "get_agent_system_prompt", return_value="test prompt"), \
                     patch.object(agent, "create_react_agent", side_effect=_capture_agent), \
                     patch.object(agent, "interrupt", side_effect=lambda payload: interrupt_calls.append(payload) or True), \
                     patch.object(approval_review, "review", side_effect=review),                      patch.object(agent, "register_exact_tool_request", return_value="allow"), \
                     patch.object(mcp_runtime, "get_langchain_tools", return_value=[tool]), \
                     patch.object(mcp_runtime, "_get_effective_config",
                                  return_value={"enabled": True, "servers": {"Manual": cfg}}):
                    agent.get_agent_graph(["mcp"])
                    return captured_tools[f"mcp_manual_{name}"].func()
            finally:
                agent._current_external_discovery_active_var.reset(discovery_token)
                agent._approval_mode_var.reset(mode_token)
                agent._current_turn_kind_var.reset(kind_token)
                agent.clear_agent_cache()
                with mcp_runtime._runtime_lock:
                    mcp_runtime._catalog.pop("Manual", None)

        asked = ("Approval: asked; approved by you. The reviewer asked you: You didn't ask to change notes\nran")
        full_access = {"run_without_asking": ["update_note", "delete_note"]}
        for background in (True, False):  # A workflow's run, and a chat.
            # Auto, Ask before changes (the default): the reviewer sees the routine change, told the app asks.
            verdict["value"] = ReviewVerdict("ask", "You didn't ask to change notes.")
            self.assertEqual(_build_graph_and_call("auto", "update_note", {}, background), asked)
            self.assertEqual(interrupt_calls.pop()["review"]["reason"], "You didn't ask to change notes.")
            payload, risks = reviewed.pop()
            self.assertEqual(payload["tool"], "mcp_manual_update_note")
            self.assertTrue(any("app's access says to ask" in risk for risk in risks))
            # ...and runs it without asking the person when it clearly matches the request.
            verdict["value"] = ReviewVerdict("approve", "You asked to update the note.")
            self.assertEqual(_build_graph_and_call("auto", "update_note", {}, background),
                             "Approval: approved by the reviewer: You asked to update the note\nran")
            self.assertEqual((interrupt_calls, len(reviewed)), ([], 1))
            reviewed.clear()
            # Full access: the same change needs no approval at all, so nothing reviews it...
            self.assertEqual(_build_graph_and_call("auto", "update_note", full_access, background), "ran")
            self.assertEqual((interrupt_calls, reviewed), ([], []))
            # ...unless that one tool is set to ask first; and a high-impact tool needs approval whatever the access.
            verdict["value"] = ReviewVerdict("ask", "You didn't ask to change notes.")
            self.assertEqual(_build_graph_and_call("auto", "update_note",
                                                   {**full_access, "require_approval": ["update_note"]}, background), asked)
            interrupt_calls.clear()
            self.assertEqual(_build_graph_and_call("auto", "delete_note", full_access, background), asked)
            interrupt_calls.clear()
            reviewed.clear()
            # Hands-off allows even the high-impact one, asks no one, and records it.
            self.assertEqual(_build_graph_and_call("full", "delete_note", full_access, background),
                             "Approval: allowed by Hands-off\nran")
            self.assertEqual((interrupt_calls, reviewed), ([], []))
        # Ask asks the person, never the reviewer.
        self.assertEqual(_build_graph_and_call("approve", "update_note", {}), "Approval: asked; approved by you\nran")
        self.assertEqual(interrupt_calls.pop()["tool"], "mcp_manual_update_note")
        self.assertEqual((interrupt_calls, reviewed), ([], []))

    def test_mcp_dynamic_tool_display_name_uses_actual_tool(self) -> None:
        import row_bot.agent as agent

        with patch("row_bot.mcp_client.runtime.get_catalog_snapshot", return_value={
            "microsoft-learn-mcp": [
                {
                    "prefixed_name": "mcp_microsoft_learn_mcp_microsoft_docs_search",
                    "name": "microsoft_docs_search",
                }
            ]
        }):
            label = agent._resolve_tool_display_name("mcp_microsoft_learn_mcp_microsoft_docs_search")

        self.assertEqual(label, "MCP: microsoft_docs_search (microsoft-learn-mcp)")

    def test_mcp_browser_outputs_use_snapshot_compaction_without_synthetic_wind_down(self) -> None:
        import row_bot.agent as agent

        messages = [HumanMessage(content="use playwright mcp to browse a shopping site")]
        for index in range(max(agent._keep_browser_snapshots() + 2, 10)):
            messages.append(AIMessage(content="", tool_calls=[{
                "id": f"call-{index}",
                "name": "mcp_playwright_mcp_browser_snapshot",
                "args": {},
            }]))
            # Real snapshots are a few thousand tokens: enough that old ones are stubbed in one batch.
            messages.append(ToolMessage(
                content=f"URL: https://example.test/{index}\nTitle: Page {index}\n" + ("item\n" * 3000),
                name="mcp_playwright_mcp_browser_snapshot",
                tool_call_id=f"call-{index}",
            ))

        with patch.object(agent, "get_context_size", return_value=120000), \
             patch.object(agent, "is_background_workflow", return_value=False):
            result = agent._pre_model_trim({
                "execution_budget": new_execution_budget("mcp-browser-trim"),
                "messages": messages,
            })["llm_input_messages"]

        tool_texts = [msg.content for msg in result if getattr(msg, "type", "") == "tool"]
        self.assertTrue(any("[Prior browser snapshot" in text for text in tool_texts))
        system_text = "\n".join(str(msg.content) for msg in result if getattr(msg, "type", "") == "system")
        self.assertNotIn("Stop browsing now", system_text)

        self.assertTrue(agent._is_browser_tool_name("mcp_playwright_mcp_browser_take_screenshot"))
        self.assertEqual(agent._browser_action_name("mcp_playwright_mcp_browser_take_screenshot"), "take_screenshot")

    def test_row_bot_status_mcp_tool_toggle_controls_global_client(self) -> None:
        cfg = self._reload_config()
        import row_bot.mcp_client.runtime as runtime
        runtime = self._reload(runtime)
        import row_bot.tools.mcp_tool # noqa: F401 - registers the MCP parent tool
        from row_bot import tools
        from row_bot.tools import registry as tool_registry
        from row_bot.tools.row_bot_status_tool import _update_setting

        with patch.object(runtime, "discover_enabled_servers") as discover_mock:
            cfg.set_global_enabled(True)

        self.assertTrue(cfg.is_globally_enabled())
        self.assertTrue(tool_registry.is_enabled("mcp"))
        discover_mock.assert_called_once()

        with patch("langgraph.types.interrupt", return_value=True), \
             patch.object(runtime, "shutdown") as shutdown_mock:
            result = _update_setting("tool_toggle", "External MCP Tools:off")

        self.assertIn("MCP client and tool 'External MCP Tools' disabled", result)
        self.assertFalse(cfg.is_globally_enabled())
        self.assertFalse(tool_registry.is_enabled("mcp"))
        shutdown_mock.assert_called_once()

        with patch("langgraph.types.interrupt", return_value=True), \
             patch.object(runtime, "discover_enabled_servers") as discover_mock:
            result = _update_setting("tool_toggle", "mcp:on")

        self.assertIn("External MCP Tools is on.", result)
        self.assertTrue(cfg.is_globally_enabled())
        self.assertTrue(tool_registry.is_enabled("mcp"))
        discover_mock.assert_called_once()

    @pytest.mark.slow
    def test_bad_stdio_server_reports_failure_without_tools(self) -> None:
        cfg = self._reload_config()
        import row_bot.mcp_client.runtime as runtime

        if not runtime.sdk_available():
            self.skipTest("mcp SDK is not installed")

        next_config = cfg.load_config()
        next_config["enabled"] = True
        next_config["servers"]["broken"] = cfg.normalize_server_config("broken", {
            "enabled": True,
            "transport": "stdio",
            "command": sys.executable,
            "args": ["-c", "import sys; sys.exit(3)"],
            "connect_timeout": 5,
            "tool_timeout": 5,
        })
        cfg.save_config(next_config)

        runtime.shutdown()
        runtime = self._reload(runtime)
        runtime.discover_enabled_servers()

        deadline = time.monotonic() + 10
        summary = runtime.get_status_summary()
        while time.monotonic() < deadline:
            summary = runtime.get_status_summary()
            server_status = summary["servers"].get("broken", {})
            if server_status.get("status") == "failed":
                break
            time.sleep(0.1)
        else:
            self.fail(f"Timed out waiting for MCP failure status: {summary}")

        server_status = summary["servers"]["broken"]
        self.assertEqual(server_status["status"], "failed")
        self.assertTrue(server_status["last_error"])
        self.assertEqual(runtime.get_langchain_tools(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)


def test_the_sdks_own_transport_errors_never_log_an_address(caplog):
    import logging
    from row_bot.mcp_client import runtime  # noqa: F401 -- installs the transport log filter
    key = "k7Qx9vR2mP4tL8wZ3nB6"
    try:
        raise RuntimeError(f"Client error '401' for url 'https://mcp.example.test/s/{key}/messages'")
    except RuntimeError:
        logging.getLogger("mcp.client.sse").error("Error in post_writer", exc_info=True)
    assert "MCP transport error (RuntimeError)" in caplog.text and key not in caplog.text


def test_a_stopping_hosted_session_may_end_itself_and_send_nothing_else():
    import asyncio
    import httpx
    import pytest
    from row_bot.mcp_client import auth

    def stopping():
        raise asyncio.CancelledError
    url = "https://mcp.example.test/mcp"
    _, options = auth.transport_options("Hosted", {"transport": "streamable_http", "url": url}, validate=stopping)
    guard = options["httpx_client_factory"]().event_hooks["request"][0]
    asyncio.run(guard(httpx.Request("DELETE", url)))  # Ends the session the server gave; cleanup can finish.
    for request in (httpx.Request("POST", url), httpx.Request("DELETE", "https://mcp.example.test/other")):
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(guard(request))


def test_a_stopping_signed_in_session_may_end_itself_but_never_renews_to_do_it():
    import asyncio
    import time
    import httpx
    import pytest
    from row_bot.mcp_client import auth

    def stopping():
        raise asyncio.CancelledError
    url = "https://mcp.example.test/mcp"

    async def first(provider, request):
        flow = provider.async_auth_flow(request)
        try:
            return await anext(flow)
        finally:
            await flow.aclose()

    def provider(expires_at):
        storage = auth.TokenStorage("a" * 32, "b" * 64, validate=stopping, data={"binding": "b" * 64, "expires_at": expires_at,
            "tokens": {"access_token": "synthetic-access", "token_type": "Bearer", "refresh_token": "synthetic-refresh"}})
        return auth.oauth_provider(url, "http://127.0.0.1:8766" + auth.CALLBACK_PATH, storage)
    sent = asyncio.run(first(provider(time.time() + 3600), httpx.Request("DELETE", url)))
    assert sent.method == "DELETE" and sent.headers["authorization"] == "Bearer synthetic-access"
    with pytest.raises(asyncio.CancelledError):  # Anything else stays stopped.
        asyncio.run(first(provider(time.time() + 3600), httpx.Request("POST", url)))
