import json
import os
import re
from contextlib import ExitStack
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit

import yaml
import pytest

from scripts.docs.collect_inventory import ROOT, build_inventory
from scripts.docs.generate_llms_txt import generate
from scripts.docs.generate_mdx import check_pages, render_pages
from scripts.docs.sync_github_pages import (
    HAND_CURATED_MARKETING_FILES,
    HAND_CURATED_PUBLISHED_FILES,
    check_sync,
    sync,
)
from scripts.docs.validate_public_docs import validate


class _PublishedLinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        if values.get("id"):
            self.ids.add(values["id"])
        if tag == "a" and values.get("href"):
            self.hrefs.append(values["href"])


def test_public_docs_inventory_has_core_sections() -> None:
    inventory = build_inventory()

    assert inventory["version"]["version"] != "unknown"
    assert any(tool["id"] == "browser" for tool in inventory["tools"])
    assert any(provider["id"] == "ollama" for provider in inventory["providers"])
    assert any(tab["title"] == "Models" for tab in inventory["settings"])
    assert any(tab["title"] == "Workflows" for tab in inventory["home_tabs"])
    assert any(channel["id"] == "telegram" for channel in inventory["channels"])
    assert any(skill["id"] == "task_automation" for skill in inventory["skills"])
    assert any(server["id"] == "microsoft-playwright" for server in inventory["mcp"])
    assert any(plugin["id"] == "plugin-manifest" for plugin in inventory["plugins"])
    assert any(path["id"] == "threads_db" for path in inventory["data_paths"])
    assert any(rule["id"] == "approve" for rule in inventory["safety"])
    assert any(page["path"] == "index.mdx" for page in inventory["docs_pages"])
    controls = inventory["settings_controls"]
    assert {row["page_id"] for row in controls} <= {page["id"] for page in inventory["settings"]}

    def opens_its_row(row: dict) -> bool:
        route = urlsplit(row["app_route"])
        page = f"/app-v2/settings/{row['page_id']}"
        # A row that is its own page (an app such as Google) opens that page; one that lives in Home, its tab.
        return route.path == "/app-v2/" and route.query.startswith("tab=") or (route.path == page and route.fragment == row["anchor"]) or (
            route.path.startswith(page + "/") and not route.fragment
        )

    assert all(
        opens_its_row(row)
        and row["source"] == f"frontend/src/features/settings/model.ts#{row['anchor']}"
        for row in controls
    )
    assert inventory["cli_options"]
    assert "SUPPRESS" not in {row["default"] for row in inventory["cli_options"]}
    assert inventory["environment"]


def test_inventory_sources_never_carry_line_numbers() -> None:
    inventory = build_inventory()
    sources = [
        str(row.get("source") or "")
        for section in inventory.values()
        if isinstance(section, list)
        for row in section
        if isinstance(row, dict)
    ]

    assert len(sources) > 100
    assert [source for source in sources if re.search(r"\.\w+:\d+", source)] == []
    assert all(row["source"] == "src/row_bot/launcher.py" for row in inventory["cli_options"] if row["command"] == "row-bot")


def _write_react_client(root: Path, model: str, settings: str, home: str, home_tabs: str) -> None:
    files = {
        "frontend/src/features/settings/model.ts": model,
        "docs-content/metadata/settings.yml": settings,
        "frontend/src/features/shell/Home.tsx": home,
        "docs-content/metadata/home_tabs.yml": home_tabs,
    }
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


_MODEL = """
export const settingsGroups = [
  { id: 'general', label: 'General', leaves: ['preferences'] },
  // A trailing comment and comma must not matter.
  { id: 'system', label: 'System', leaves: ['access'], },
] as const;
const leafLabels: Record<SettingsLeafId, string> = {
  preferences: 'Preferences',
  access: "Devices & remote access",
};
export const settingsKeywords: Record<SettingsLeafId, string> = {
  preferences: 'identity',
  'access': 'phone qr',
};
export const settingsRows: SettingsRow[] = [
  { leaf: 'preferences', anchor: 'identity.name', label: 'Assistant name' },
  /* block comment */
  { leaf: 'access', anchor: 'devices', label: 'Your devices', keywords: 'sessions' },
];
"""
_SETTINGS = """
pages:
  preferences: {description: Identity., docs_route: /docs/settings/preferences}
  access: {description: Devices., docs_route: /docs/operations/remote-access, security: Owner access.}
"""
_HOME = "const homeTabs = ['overview', 'monitor'];\nexport default function Home() {}\n"
_HOME_TABS = """
tabs:
  overview: {title: Overview, docs_route: /docs/home/, source: frontend/src/features/home/OverviewHome.tsx}
  monitor: {title: Monitor, docs_route: /docs/home/monitor, source: frontend/src/features/home/MonitorHome.tsx}
"""


def test_settings_and_home_inventory_read_the_react_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import scripts.docs.collect_inventory as collector

    _write_react_client(tmp_path, _MODEL, _SETTINGS, _HOME, _HOME_TABS)
    monkeypatch.setattr(collector, "ROOT", tmp_path)

    pages = collector.collect_settings()
    assert [(page["id"], page["title"], page["category"]) for page in pages] == [
        ("preferences", "Preferences", "General"),
        ("access", "Devices & remote access", "System"),
    ]
    assert pages[1]["app_route"] == "/app-v2/settings/access"
    assert pages[1]["security"] == "Owner access."
    assert collector.collect_settings_controls() == [
        {
            "id": "preferences-identity-name",
            "page_id": "preferences",
            "page": "Preferences",
            "category": "General",
            "label": "Assistant name",
            "anchor": "identity.name",
            "keywords": "",
            "app_route": "/app-v2/settings/preferences#identity.name",
            "docs_route": "/docs/settings/preferences",
            "source": "frontend/src/features/settings/model.ts#identity.name",
        },
        {
            "id": "access-devices",
            "page_id": "access",
            "page": "Devices & remote access",
            "category": "System",
            "label": "Your devices",
            "anchor": "devices",
            "keywords": "sessions",
            "app_route": "/app-v2/settings/access#devices",
            "docs_route": "/docs/operations/remote-access",
            "source": "frontend/src/features/settings/model.ts#devices",
        },
    ]
    assert [(tab["id"], tab["app_route"]) for tab in collector.collect_home_tabs()] == [
        ("overview", "/app-v2/?tab=overview"),
        ("monitor", "/app-v2/?tab=monitor"),
    ]


@pytest.mark.parametrize(
    ("model", "settings", "home_tabs", "message"),
    [
        (_MODEL.replace("export const settingsRows", "const renamedRows"), _SETTINGS, _HOME_TABS, "settingsRows` not found"),
        (_MODEL.replace("{ leaf: 'preferences', anchor: 'identity.name', label: 'Assistant name' },", "...extraRows,"), _SETTINGS, _HOME_TABS, "not a plain literal"),
        (_MODEL.replace("leaf: 'access', anchor", "leaf: 'gone', anchor"), _SETTINGS, _HOME_TABS, "needs a known page"),
        (_MODEL, _SETTINGS.replace("  access:", "  utilities:"), _HOME_TABS, "missing access; unknown utilities"),
        (_MODEL, _SETTINGS, _HOME_TABS.replace("  monitor:", "  designer:"), "missing monitor; unknown designer"),
    ],
)
def test_react_inventory_fails_loudly_when_the_client_and_metadata_disagree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, model: str, settings: str, home_tabs: str, message: str,
) -> None:
    import scripts.docs.collect_inventory as collector

    _write_react_client(tmp_path, model, settings, _HOME, home_tabs)
    monkeypatch.setattr(collector, "ROOT", tmp_path)

    with pytest.raises(ValueError, match=re.escape(message)):
        collector.collect_settings_controls()
        collector.collect_home_tabs()


def test_progressive_tools_and_skills_are_documented_at_public_entry_points() -> None:
    guide = (ROOT / "docs-site" / "docs" / "guides" / "progressive-tools-and-skills.mdx").read_text(
        encoding="utf-8"
    )
    tools = (ROOT / "docs-site" / "docs" / "settings" / "tools.mdx").read_text(
        encoding="utf-8"
    )
    skills = (ROOT / "docs-site" / "docs" / "skills" / "index.mdx").read_text(
        encoding="utf-8"
    )
    docs_index = (ROOT / "docs-site" / "docs" / "index.mdx").read_text(encoding="utf-8")
    marketing = (ROOT / "docs" / "features.html").read_text(encoding="utf-8")
    generated_controls = (
        ROOT / "docs-site" / "docs" / "reference" / "generated" / "settings-controls.mdx"
    ).read_text(encoding="utf-8")

    for phrase in (
        "Only the ones a request needs",
        "All of them, every time",
        "MCP servers, plugins, Custom Tools, and channels",
        "Up to five automatically selected skills",
        "cannot grant a tool that its profile denies",
        "real integration name",
    ):
        assert phrase in guide
    assert "progressive capability loading" in tools
    assert "parent task or child Agent" in skills
    assert "/docs/guides/progressive-tools-and-skills" in docs_index
    assert "Progressive external tools" in marketing
    assert "| How tools are offered | capability loading external tools apps plugins | `/app-v2/settings/tools#capability-loading` |" in generated_controls


def test_reasoning_controls_are_documented_at_public_entry_points() -> None:
    # The guide's wording is checked against the app by the docs drift checks, not pinned here.
    docs_root = ROOT / "docs-site" / "docs"
    chat = (docs_root / "chat" / "index.mdx").read_text(encoding="utf-8")
    models = (docs_root / "configuration" / "models-and-providers.mdx").read_text(
        encoding="utf-8"
    )
    channels = (docs_root / "integrations" / "channels.mdx").read_text(encoding="utf-8")
    sidebar = (ROOT / "docs-site" / "sidebars.ts").read_text(encoding="utf-8")

    assert "/docs/chat/reasoning-controls" in chat
    assert "/docs/chat/reasoning-controls" in models
    assert "`/reasoning`" in channels
    assert "'chat/reasoning-controls'" in sidebar


def test_all_published_html_internal_links_resolve() -> None:
    publish_root = ROOT / "docs"
    pages = sorted(publish_root.rglob("*.html"))
    parsed: dict[Path, _PublishedLinkParser] = {}

    def parse(path: Path) -> _PublishedLinkParser:
        if path not in parsed:
            parser = _PublishedLinkParser()
            parser.feed(path.read_text(encoding="utf-8"))
            parsed[path] = parser
        return parsed[path]

    for page in pages:
        for href in parse(page).hrefs:
            parts = urlsplit(href)
            if parts.scheme or parts.netloc or href.startswith(("mailto:", "tel:")):
                continue
            if parts.path.startswith("/"):
                target = publish_root / unquote(parts.path.lstrip("/"))
            else:
                target = page.parent / unquote(parts.path)
            if not parts.path:
                target = page
            if target.is_dir() or (not target.suffix and (target / "index.html").is_file()):
                target = target / "index.html"
            assert target.is_file(), f"{page.relative_to(publish_root)}: {href}"
            if parts.fragment:
                assert unquote(parts.fragment) in parse(target).ids, (
                    f"{page.relative_to(publish_root)}: {href}"
                )


@pytest.mark.skipif(os.environ.get("ROW_BOT_DOCS_PUBLISH", "").lower() not in {"1", "true"},
                    reason="The reference pages are regenerated when the docs are published (scripts/docs/publish.py)")
def test_generated_mdx_pages_are_current() -> None:
    errors = check_pages(render_pages(build_inventory()))
    assert errors == []


def test_environment_inventory_requires_exact_names_or_env_aliases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import scripts.docs.collect_inventory as collector

    source = tmp_path / "src" / "row_bot"
    source.mkdir(parents=True)
    (source / "literal.py").write_text(
        'value = getenv("ROW_BOT_NATIVE")\n# ROW_BOT_PORT=8081\n', encoding="utf-8",
    )
    (source / "aliases.py").write_text(
        'host = getenv(ROW_BOT_HOST_ENV)\nport = getenv(ROW_BOT_PORT_ENV)\n', encoding="utf-8",
    )
    (source / "unrelated.py").write_text(
        '__ROW_BOT_NATIVE_CLIENT__\nPRE_ROW_BOT_NATIVE\nROW_BOT_NATIVE_EXTRA\n'
        'ROW_BOT_NATIVELY\nROW_BOT_PORT_ENV_EXTRA\n', encoding="utf-8",
    )
    monkeypatch.setattr(collector, "ROOT", tmp_path)

    rows = {row["variable"]: row["source"] for row in collector.collect_environment()}
    assert rows["ROW_BOT_NATIVE"] == "src/row_bot/literal.py"
    assert rows["ROW_BOT_HOST"] == "src/row_bot/aliases.py"
    assert rows["ROW_BOT_PORT"] == "src/row_bot/aliases.py, src/row_bot/literal.py"


def test_generated_mdx_is_stable_after_inventory_json_round_trip() -> None:
    inventory = build_inventory()
    serialized = json.loads(json.dumps(inventory, sort_keys=True))

    assert render_pages(inventory) == render_pages(serialized)


def test_github_pages_sync_preserves_marketing_files(tmp_path: Path) -> None:
    build_dir = tmp_path / "build"
    publish_dir = tmp_path / "publish"
    for name in ("assets", "docs", "img", "oauth", "pagefind", "search"):
        source = build_dir / name
        source.mkdir(parents=True)
        (source / "artifact.txt").write_text(name, encoding="utf-8")
    pagefind = build_dir / "pagefind"
    (pagefind / "fragment").mkdir()
    (pagefind / "index").mkdir()
    (pagefind / "pagefind.js").write_text("runtime", encoding="utf-8")
    (pagefind / "pagefind-ui.css").write_text("styles", encoding="utf-8")
    (pagefind / "wasm.unknown.pagefind").write_bytes(b"wasm")
    (pagefind / "fragment" / "source.pf_fragment").write_bytes(b"fragment")
    (pagefind / "index" / "source.pf_index").write_bytes(b"index")
    (pagefind / "pagefind.en_source.pf_meta").write_bytes(b"metadata")
    (pagefind / "pagefind-entry.json").write_text(
        json.dumps({"version": "1", "languages": {"en": {"hash": "source", "page_count": 1}}}),
        encoding="utf-8",
    )
    for name in ("llms-full.txt", "llms.txt", "sitemap.xml"):
        (build_dir / name).write_text(name, encoding="utf-8")
    publish_dir.mkdir()
    marketing_files = {}
    for index, name in enumerate(HAND_CURATED_MARKETING_FILES):
        marketing = publish_dir / name
        payload = f"marketing-{index}".encode()
        marketing.write_bytes(payload)
        marketing_files[marketing] = payload
    obsolete = publish_dir / "docs.html"
    obsolete.write_text("old route format", encoding="utf-8")
    curated_relative = HAND_CURATED_PUBLISHED_FILES[0]
    build_curated = build_dir / Path(*curated_relative.split("/"))
    build_curated.parent.mkdir(parents=True, exist_ok=True)
    build_curated.write_bytes(b"generated replacement")
    published_curated = publish_dir / Path(*curated_relative.split("/"))
    published_curated.parent.mkdir(parents=True, exist_ok=True)
    published_curated.write_bytes(b"approved hand-curated image")

    sync(build_dir, publish_dir)

    assert check_sync(build_dir, publish_dir) == []
    assert all(path.read_bytes() == payload for path, payload in marketing_files.items())
    assert published_curated.read_bytes() == b"approved hand-curated image"
    assert not obsolete.exists()
    published_entry = publish_dir / "pagefind" / "pagefind-entry.json"
    published_entry.write_text(
        json.dumps({"version": "1", "languages": {"en": {"hash": "linux", "page_count": 1}}}),
        encoding="utf-8",
    )
    assert check_sync(build_dir, publish_dir) == []
    (publish_dir / "docs" / "artifact.txt").write_text("stale", encoding="utf-8")
    assert check_sync(build_dir, publish_dir) == [
        f"Published directory is stale: {(publish_dir / 'docs').resolve()}"
    ]


def test_the_sign_in_client_metadata_is_published_at_the_address_it_names() -> None:
    path = Path("oauth") / "client-metadata.json"
    published = json.loads((ROOT / "docs" / path).read_text(encoding="utf-8"))
    assert published == json.loads((ROOT / "docs-site" / "static" / path).read_text(encoding="utf-8"))
    site = (ROOT / "docs" / "CNAME").read_text(encoding="utf-8").strip()
    assert published["client_id"] == f"https://{site}/{path.as_posix()}"  # A client metadata document names itself.
    assert published["token_endpoint_auth_method"] == "none"
    assert all(urlsplit(uri).hostname == "127.0.0.1" for uri in published["redirect_uris"])


def test_llms_txt_generation_covers_docs_routes(tmp_path: Path) -> None:
    docs_root = ROOT / "docs-site" / "docs"
    generate(docs_root, tmp_path)

    llms = (tmp_path / "llms.txt").read_text(encoding="utf-8")
    llms_full = (tmp_path / "llms-full.txt").read_text(encoding="utf-8")

    assert "# Row-Bot Docs" in llms
    assert "[Row-Bot Documentation](/docs/)" in llms
    assert "Route: /docs/reference/generated/tools" in llms
    assert "Route: /docs/" in llms_full
    assert (tmp_path / "docs" / "llms.txt").is_file()
    assert (tmp_path / "docs" / "llms-full.txt").is_file()
    for path in sorted(docs_root.rglob("*.mdx")) + sorted(docs_root.rglob("*.md")):
        from scripts.docs.schemas import public_route_for_doc

        assert public_route_for_doc(path, docs_root) in llms


def test_llms_full_keeps_each_guides_lines_steps_and_separators(tmp_path: Path) -> None:
    """G31: every page used to be one line, with "Settings › System" read as "Settings System"."""
    docs_root = tmp_path / "docs"
    docs_root.mkdir()
    (docs_root / "system.mdx").write_text(
        "---\ntitle: System\n---\n\nimport Screenshot from '@site/src/components/Screenshot';\n\n"
        "<Screenshot id=\"x\" alt=\"System\" />\n\n## Logs\n\n1. Open **Settings › System**.\n"
        "2. Raise **Log detail**.\n",
        encoding="utf-8",
    )
    generate(docs_root, tmp_path / "out")
    full = (tmp_path / "out" / "llms-full.txt").read_text(encoding="utf-8")

    assert "## Logs\n\n1. Open **Settings › System**.\n2. Raise **Log detail**." in full
    assert "Screenshot" not in full



def test_screenshot_manifest_is_real_ui_and_safe() -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    screenshots = capture._load_manifest()

    required = [shot for shot in screenshots.values() if shot["status"] == "required"]
    assert len(screenshots) >= 20
    assert len(required) >= 20
    assert all(shot["status"] in {"required", "deferred"} for shot in screenshots.values())
    assert all(
        shot.get("alt") and shot.get("title") and shot.get("output") and shot.get("docs_pages")
        for shot in screenshots.values()
    )
    assert all("/docs-mode/" not in shot.get("route", "") for shot in screenshots.values())
    # A capture target, when present, opens the React client; none may be partial.
    assert all(capture._capture_target_problems(shot) == [] for shot in screenshots.values())
    assert all(shot.get("source") in {"isolated-demo-data", "isolated-first-launch"} for shot in required)
    expected_dimensions = {"desktop": (3840, 2160), "wide": (3840, 2160), "mobile": (390, 844)}
    assert all(shot.get("viewport") in expected_dimensions for shot in required)
    home_knowledge = screenshots["home-knowledge"]
    assert home_knowledge["capture_policy"] == "hand-curated"
    assert home_knowledge["dimension_policy"] == "flexible"
    assert len(home_knowledge["curated_sha256"]) == 64


def test_hand_curated_home_screenshot_matches_both_approved_copies() -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    manifest = capture._load_manifest()
    shot = manifest["home-knowledge"]
    source = (
        ROOT
        / "docs-site"
        / "static"
        / "img"
        / "screenshots"
        / "real-ui"
        / "home-knowledge.png"
    )
    published = (
        ROOT
        / "docs"
        / "img"
        / "screenshots"
        / "real-ui"
        / "home-knowledge.png"
    )

    assert capture._validate_image(source, {"id": "home-knowledge", **shot}) == []
    assert capture._validate_image(published, {"id": "home-knowledge", **shot}) == []
    assert source.read_bytes() == published.read_bytes()


def test_the_capture_refuses_a_page_build_older_than_the_clients_sources(tmp_path: Path) -> None:
    import os

    import scripts.docs.capture_real_ui_screenshots as capture

    def write(relative: str, when: int) -> None:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
        os.utime(path, (when, when))

    assert "no client build" in capture._client_build_problem(tmp_path)
    write("frontend/index.html", 1_700_000_000)
    write("frontend/src/App.tsx", 1_700_000_000)
    write("contracts/client-platform/v1/typescript/client.ts", 1_700_000_000)
    write("frontend/dist/.vite/manifest.json", 1_700_000_100)
    assert capture._client_build_problem(tmp_path) == ""

    write("frontend/src/App.test.tsx", 1_700_000_200)  # a test isn't built
    assert capture._client_build_problem(tmp_path) == ""
    for source in ("frontend/src/App.tsx", "contracts/client-platform/v1/typescript/client.ts"):
        write(source, 1_700_000_200)
        problem = capture._client_build_problem(tmp_path)
        assert "older than the client's sources" in problem
        assert capture.CLIENT_BUILD_COMMAND in problem
        write(source, 1_700_000_000)

def test_capture_preserves_hand_curated_screenshot_without_opening_a_browser() -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    class BrowserMustNotOpen:
        def new_page(self, **_kwargs):
            raise AssertionError("hand-curated screenshots must not be recaptured")

    record = capture._capture_one(
        BrowserMustNotOpen(),
        0,
        "home-knowledge",
        {
            "title": "Knowledge Home tab",
            "output": "home-knowledge.png",
            "capture_policy": "hand-curated",
        },
    )

    assert record["status"] == "ok"
    assert record["preserved"] is True
    assert record["reason"] == "hand-curated asset preserved"


def test_phone_shots_are_a_connected_phone_and_computer_shots_are_not(tmp_path, monkeypatch) -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    monkeypatch.setattr(capture, "REPORT", tmp_path / "report.json")
    opened: dict[str, dict] = {}
    routes: list[str] = []

    class Page:
        def route(self, pattern, _handler):
            routes.append(pattern)

        def goto(self, *_args, **_kwargs):
            raise RuntimeError("far enough")

        def close(self):
            pass

    class Browser:
        def new_page(self, **kwargs):
            opened[current] = kwargs
            return Page()

    for current in ("desktop", "mobile"):
        capture._capture_one(Browser(), 1, current, {"viewport": current, "route": "/app-v2/", "capture_selector": "body"})
    assert opened["mobile"]["has_touch"] and opened["mobile"]["is_mobile"]
    assert "has_touch" not in opened["desktop"]
    assert routes == ["**/api/v1/handshake"]

    class Response:
        def json(self):
            return {
                "application_capabilities": ["client:settings", "native:terminal", "computer:interactive"],
                "place": {"kind": "this_computer", "host_name": None},
                "authentication_kind": "local_owner",
            }

    class Route:
        def fetch(self):
            return Response()

        def fulfill(self, *, response, json):
            self.view = json

    route = Route()
    capture._as_connected_phone(route)
    assert route.view["application_capabilities"] == ["client:settings"]
    assert route.view["place"] == {"kind": "server", "host_name": None}
    assert route.view["authentication_kind"] == "session"


def test_mobile_screenshots_render_at_native_width() -> None:
    component = (ROOT / "docs-site" / "src" / "components" / "Screenshot.tsx").read_text(encoding="utf-8")
    styles = (ROOT / "docs-site" / "src" / "css" / "custom.css").read_text(encoding="utf-8")

    assert "id.startsWith('mobile-')" in component
    version = re.search(r'__version__ = "([^"]+)"',
                        (ROOT / "src" / "row_bot" / "version.py").read_text(encoding="utf-8")).group(1)
    assert f"const SCREENSHOT_REVISION = '{version}';" in component
    assert ".png?v=${SCREENSHOT_REVISION}" in component
    assert "rowBotScreenshotMobile" in component
    assert "width={isMobile ? 390 : undefined}" in component
    assert ".rowBotScreenshotMobile" in styles
    assert "width: min(100%, 390px);" in styles


def test_conceptual_guides_link_to_configuration_pages() -> None:
    concepts = ROOT / "docs-site" / "docs" / "concepts"
    expected = {
        "request-lifecycle.mdx": "/docs/configuration/models-and-providers",
        "memory-knowledge-and-dream-cycle.mdx": "/docs/settings/knowledge",
        "profiles-goals-and-agents.mdx": "/docs/profiles-goals-agents/",
        "background-workflows.mdx": "/docs/guides/workflows",
        "extensions-and-trust.mdx": "/docs/extending/",
    }

    for filename, configuration_route in expected.items():
        content = (concepts / filename).read_text(encoding="utf-8")
        assert configuration_route in content


def test_docs_navigation_returns_to_the_marketing_landing_page() -> None:
    config = (ROOT / "docs-site" / "docusaurus.config.ts").read_text(encoding="utf-8")
    docs_home = (ROOT / "docs-site" / "src" / "pages" / "index.tsx").read_text(
        encoding="utf-8"
    )

    assert "const landingPageUrl = 'https://row-bot.ai/';" in config
    assert config.count("href: landingPageUrl") == 3
    assert "{href: landingPageUrl, label: 'Home'" in config
    assert "label: 'Download'" in config
    assert "href: installationUrl" in config
    assert "const installationUrl = 'https://row-bot.ai/#install';" in config
    assert "https://row-bot.ai/features.html" in config
    assert "https://row-bot.ai/architecture.html" in config
    assert "https://row-bot.ai/contact.html" in config
    assert "github.com/siddsachar/row-bot/releases/latest" not in config
    assert 'href="https://row-bot.ai/#install"' in docs_home
    assert "github.com/siddsachar/row-bot/releases/latest" not in docs_home


def test_sitemap_source_includes_marketing_pages_without_shadow_copies() -> None:
    config = (ROOT / "docs-site" / "docusaurus.config.ts").read_text(encoding="utf-8")

    for url in (
        "https://row-bot.ai/features.html",
        "https://row-bot.ai/architecture.html",
        "https://row-bot.ai/research.html",
        "https://row-bot.ai/contact.html",
    ):
        assert url in config
    assert "404.html" not in config
    assert not (ROOT / "docs-site" / "static" / "architecture.html").exists()
    assert not (ROOT / "docs-site" / "static" / "contact.html").exists()


def test_docs_ci_build_regenerates_llm_exports_before_building() -> None:
    package = json.loads(
        (ROOT / "docs-site" / "package.json").read_text(encoding="utf-8")
    )
    scripts = package["scripts"]

    assert scripts["generate:llms"] == (
        "python ../scripts/docs/generate_llms_txt.py "
        "--docs-root docs-site/docs --out-dir docs-site/static"
    )
    assert scripts["build:ci"].startswith("npm run generate:llms && ")


def test_docs_workflow_uses_the_canonical_build_container() -> None:
    workflow = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "docs.yml").read_text(encoding="utf-8")
    )
    build_job = workflow["jobs"]["build"]
    image = build_job["env"]["DOCS_NODE_IMAGE"]
    platform = build_job["env"]["DOCS_NODE_PLATFORM"]
    steps = build_job["steps"]
    build_step = next(
        step
        for step in steps
        if step["name"] == "Build and verify published docs in canonical container"
    )

    assert image == "node:20.20.2-bookworm"
    assert platform == "linux/amd64"
    assert not any(
        step.get("uses", "").startswith("actions/setup-node") for step in steps
    )
    assert "docker run --rm" in build_step["run"]
    assert '"$DOCS_NODE_PLATFORM"' in build_step["run"]
    assert '"$DOCS_NODE_IMAGE"' in build_step["run"]
    assert "npm ci && npm run build:ci" in build_step["run"]
    assert "sync_github_pages.py --check" in build_step["run"]
    readme = (ROOT / "docs-site" / "README.md").read_text(encoding="utf-8")
    assert image in readme
    assert f"--platform {platform}" in readme


def test_docs_build_inputs_have_canonical_line_endings() -> None:
    attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")

    for pattern in (
        "docs-content/**/*.md",
        "docs-content/**/*.yml",
        "docs-site/**/*.css",
        "docs-site/**/*.js",
        "docs-site/**/*.json",
        "docs-site/**/*.md",
        "docs-site/**/*.mdx",
        "docs-site/**/*.ts",
        "docs-site/**/*.tsx",
        "docs/assets/**/*.js",
        "docs/docs/**/*.html",
        "docs/pagefind/**/*.js",
        "docs/search/**/*.html",
        "scripts/docs/**/*.py",
    ):
        assert f"{pattern} text eol=lf" in attributes


def test_authoritative_surface_map_has_one_outcome_per_surface() -> None:
    data = yaml.safe_load(
        (ROOT / "docs-content" / "metadata" / "ui_surfaces.yml").read_text(encoding="utf-8")
    )
    surfaces = data["surfaces"]
    screenshots = yaml.safe_load(
        (ROOT / "docs-content" / "metadata" / "screenshots.yml").read_text(encoding="utf-8")
    )["screenshots"]

    assert data["authority"] == "public-docs-surface-coverage"
    assert len(surfaces) >= 40
    for surface in surfaces.values():
        assert surface["status"] in {"ready", "missing"}
        assert surface["capture_type"] in {"automated", "manual"}
        assert bool(surface.get("screenshot_id")) != bool(surface.get("no_image_reason"))
        if surface.get("screenshot_id"):
            assert surface["screenshot_id"] in screenshots


def test_capture_refuses_screenshots_without_a_react_target(monkeypatch) -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    def must_not_run(*_args, **_kwargs):
        raise AssertionError("capture prepared a profile or launched the app")

    monkeypatch.setattr(capture, "_safe_capture_data_dir", must_not_run)
    monkeypatch.setattr(capture, "_launch_app", must_not_run)
    retired = {
        "title": "Providers settings",
        "output": "settings-providers.png",
        "route": "/?settings_tab=Providers",
        "capture_selector": "main",
        "expected_text": ["Providers"],
    }
    react = {**retired, "route": "/app-v2/settings/providers"}

    assert capture._capture_target_problems(react) == []
    assert capture._capture_target_problems({"title": "No target"}) == []
    assert capture._capture_target_problems({"route": "/app-v2/?tab=monitor"}) == [
        "capture target is missing capture_selector",
        "capture target is missing expected_text",
    ]
    with pytest.raises(RuntimeError, match="React capture targets have not been written") as refused:
        capture.capture(
            {
                "settings-providers": retired,
                "home-monitor": {"title": "Monitor", "output": "home-monitor.png"},
                "settings-models": {**react, "route": "/app-v2/settings/models"},
            },
            scenario="full",
        )
    assert "home-monitor, settings-providers." in str(refused.value)
    assert "settings-models" not in str(refused.value)


def test_capture_rejects_the_real_user_data_directory(tmp_path: Path, monkeypatch) -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    real_dir = tmp_path / "real-profile"
    real_dir.mkdir()
    monkeypatch.setattr(capture, "_real_user_data_dir", lambda: real_dir.resolve())

    try:
        capture._safe_capture_data_dir(real_dir)
    except RuntimeError as exc:
        assert "normal Row-Bot data directory" in str(exc)
    else:  # pragma: no cover - explicit safety failure
        raise AssertionError("capture accepted the real Row-Bot data directory")


def test_capture_accepts_real_data_only_with_explicit_reviewed_opt_in(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    real_dir = tmp_path / "real-profile"
    other_dir = tmp_path / "other-profile"
    real_dir.mkdir()
    other_dir.mkdir()
    monkeypatch.setattr(capture, "_real_user_data_dir", lambda: real_dir.resolve())

    selected, temporary = capture._safe_capture_data_dir(
        real_dir,
        authorize_real_data=True,
    )

    assert selected == real_dir.resolve()
    assert temporary is None
    with pytest.raises(RuntimeError, match="exact normal Row-Bot data directory"):
        capture._safe_capture_data_dir(other_dir, authorize_real_data=True)


def test_authorized_real_capture_cannot_seed_or_switch_to_temporary_data(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    real_dir = tmp_path / "real-profile"
    real_dir.mkdir()
    monkeypatch.setattr(capture, "_real_user_data_dir", lambda: real_dir.resolve())

    with pytest.raises(RuntimeError, match="--no-seed-demo-data"):
        capture.capture(
            {},
            scenario="full",
            data_dir=real_dir,
            seed_demo_data=True,
            use_temp_data=False,
            authorize_real_data=True,
        )
    with pytest.raises(RuntimeError, match="retained data"):
        capture.capture(
            {},
            scenario="full",
            data_dir=real_dir,
            seed_demo_data=False,
            use_temp_data=True,
            authorize_real_data=True,
        )


def test_authorized_real_capture_does_not_offer_fake_provider_choices(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    launched: dict[str, object] = {}

    def fake_popen(*args, **kwargs):
        launched["args"] = args
        launched["kwargs"] = kwargs
        return SimpleNamespace()

    monkeypatch.setattr(capture, "LOG_ROOT", tmp_path / "logs")
    monkeypatch.setattr(capture.subprocess, "Popen", fake_popen)
    with ExitStack() as stack:
        capture._launch_app(43123, tmp_path / "profile", stack, real_data=True)

    env = launched["kwargs"]["env"]
    assert env["ROW_BOT_DOCS_REAL_DATA"] == "1"
    assert env["ROW_BOT_DOCS_FAKE_PROVIDERS"] == "0"


@pytest.mark.parametrize("real_data", [False, True])
def test_the_captured_app_is_never_counted_as_an_installation(tmp_path: Path, monkeypatch, real_data) -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    launched: dict[str, object] = {}
    monkeypatch.setenv("ROW_BOT_INSTALL_COUNT", "1")
    monkeypatch.setattr(capture, "LOG_ROOT", tmp_path / "logs")
    monkeypatch.setattr(capture.subprocess, "Popen", lambda *_a, **kwargs: launched.update(kwargs))
    with ExitStack() as stack:
        capture._launch_app(43123, tmp_path / "profile", stack, real_data=real_data, ollama_host="http://127.0.0.1:1")

    assert launched["env"]["ROW_BOT_INSTALL_COUNT"] == "0"


def test_the_demo_app_works_in_its_own_workspace_and_reads_a_present_search_model_offline(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    launched: dict[str, object] = {}
    monkeypatch.setattr(capture, "LOG_ROOT", tmp_path / "logs")
    monkeypatch.setattr(capture.subprocess, "Popen", lambda *_a, **kwargs: launched.update(kwargs))
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    profile = tmp_path / "profile"
    with ExitStack() as stack:
        capture._launch_app(43123, profile, stack, ollama_host="http://127.0.0.1:1", search_model_cache=tmp_path / "hf")
    env = launched["env"]
    assert env["ROW_BOT_WORKSPACE"] == str(profile / "docs-demo-workspace")
    assert env["HF_HUB_CACHE"] == str(tmp_path / "hf")
    assert env["HF_HUB_OFFLINE"] == "1"

    launched.clear()
    with ExitStack() as stack:
        capture._launch_app(43123, profile, stack, ollama_host="http://127.0.0.1:1")
    assert "HF_HUB_CACHE" not in launched["env"]


def test_the_capture_browser_never_signs_in_to_a_microsoft_account(monkeypatch) -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    launches: list[dict] = []

    def launch(**options):
        launches.append(options)
        if len(launches) == 1:
            raise RuntimeError("that executable would not start")
        return "browser"

    monkeypatch.setattr(capture, "_managed_chromium", lambda: "C:/Program Files/Microsoft/Edge/Application/msedge.exe")
    assert capture._browser_type(SimpleNamespace(chromium=SimpleNamespace(launch=launch))) == "browser"
    assert all("--disable-features=msImplicitSignin" in options["args"] for options in launches)
    assert len(launches) == 2


def test_the_capture_browser_runs_at_the_scale_its_pages_emulate(monkeypatch) -> None:
    # A browser at another scale than its page draws a design's scaled slide only in part.
    import scripts.docs.capture_real_ui_screenshots as capture

    launches: list[dict] = []
    monkeypatch.setattr(capture, "_managed_chromium", lambda: "")
    pw = SimpleNamespace(chromium=SimpleNamespace(launch=lambda **options: launches.append(options) or "browser"))

    for viewport in ("desktop", "mobile"):
        capture._browser_type(pw, capture._shot_scale({"viewport": viewport}))

    assert [options["args"][-1] for options in launches] == [
        f"--force-device-scale-factor={capture.DEVICE_SCALE['desktop']}",
        f"--force-device-scale-factor={capture.DEVICE_SCALE['mobile']}",
    ]


def test_each_scale_gets_its_own_browser_and_a_failed_one_blocks_only_its_shots(monkeypatch, tmp_path: Path) -> None:
    import contextlib
    import sys
    import types

    import scripts.docs.capture_real_ui_screenshots as capture

    launched: list[int] = []
    closed: list[int] = []

    class Browser:
        def __init__(self, scale: int) -> None:
            self.scale = scale

        def close(self) -> None:
            closed.append(self.scale)

    def browser_type(pw, scale=1):
        launched.append(scale)
        if scale == 1:
            raise RuntimeError("no phone browser")
        return Browser(scale)

    playwright = types.ModuleType("playwright.sync_api")
    playwright.sync_playwright = lambda: contextlib.nullcontext(object())
    monkeypatch.setitem(sys.modules, "playwright.sync_api", playwright)
    monkeypatch.setattr(capture, "_safe_capture_data_dir", lambda *a, **k: (tmp_path, None))
    monkeypatch.setattr(capture, "_free_port", lambda: 1)
    monkeypatch.setattr(capture, "_port_open", lambda port: False)
    monkeypatch.setattr(capture, "_start_demo_ollama", lambda stack: "")
    monkeypatch.setattr(capture, "_launch_app", lambda *a, **k: (SimpleNamespace(poll=lambda: 0), "secret"))
    monkeypatch.setattr(capture, "_wait_ping", lambda *a, **k: None)
    monkeypatch.setattr(capture, "_browser_type", browser_type)
    monkeypatch.setattr(capture, "_capture_one", lambda browser, port, shot_id, shot, **k: {
        "id": shot_id, "status": "captured", "scale": browser.scale})

    manifest = {
        "hand": {"viewport": "desktop", "capture_policy": "hand-curated", "output": "hand.png"},
        "desk-1": {"viewport": "desktop"},
        "phone-1": {"viewport": "mobile"},
        "desk-2": {"viewport": "desktop"},
        "phone-2": {"viewport": "mobile"},
    }
    records = capture._capture_profile(manifest, "full", timeout=1, data_dir=tmp_path, seed_demo_data=False,
                                       use_temp_data=False, authorize_real_data=False)
    by_id = {record["id"]: record for record in records}

    assert launched == [2, 1]  # once each, in the order shots need them; never for the hand-curated one
    assert by_id["hand"].get("preserved") is True
    assert by_id["desk-1"]["scale"] == by_id["desk-2"]["scale"] == 2
    assert all(by_id[shot]["deferred"] and "no phone browser" in by_id[shot]["reason"] for shot in ("phone-1", "phone-2"))
    assert closed == [2]


def test_a_search_model_cache_is_refused_for_a_real_profile(tmp_path: Path) -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    with pytest.raises(RuntimeError, match="demo profile only"):
        capture.capture({}, scenario="full", authorize_real_data=True, search_model_cache=tmp_path / "hf")



def test_demo_capture_runs_against_a_display_only_local_runtime(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import urllib.error
    import urllib.request

    import scripts.docs.capture_real_ui_screenshots as capture

    launched: dict[str, object] = {}

    def fake_popen(*_args, **kwargs):
        launched.update(kwargs)
        return SimpleNamespace()

    monkeypatch.setattr(capture, "LOG_ROOT", tmp_path / "logs")
    monkeypatch.setattr(capture.subprocess, "Popen", fake_popen)
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with ExitStack() as stack:
        capture._launch_app(43123, tmp_path / "profile", stack)
        host = launched["env"]["OLLAMA_HOST"]
        assert host.startswith("http://127.0.0.1:")
        with direct.open(f"{host}/api/tags", timeout=5) as response:
            listed = [model["name"] for model in json.loads(response.read())["models"]]
        assert listed == list(capture.DEMO_LOCAL_MODELS)
        chat = urllib.request.Request(
            f"{host}/api/chat",
            data=json.dumps({"model": listed[0], "messages": []}).encode(),
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as refused:
            direct.open(chat, timeout=5)
        assert refused.value.code == 503


def test_capture_seeds_first_run_screenshots_in_their_own_profile(monkeypatch) -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    profiles: dict[str, list[str]] = {}

    def fake_profile(shots, scenario, **_kwargs):
        profiles[scenario] = sorted(shots)
        return []

    monkeypatch.setattr(capture, "_capture_profile", fake_profile)
    monkeypatch.setattr(capture, "_write_report", lambda records, mode: {"records": records})
    target = {
        "title": "Demo",
        "output": "demo.png",
        "route": "/app-v2/",
        "capture_selector": "body",
        "expected_text": ["Row-Bot"],
    }

    capture.capture(
        {
            "first": {**target, "scenario": "first-run"},
            "home": {**target, "scenario": "configured"},
            "phone": {**target, "scenario": "mobile"},
        },
        scenario="full",
    )

    assert profiles == {"first-run": ["first"], "full": ["home", "phone"]}


def test_authorized_real_capture_uses_stable_anchors_not_demo_text() -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    selected = capture._real_data_shot({
        "route": "/app-v2/?tab=workflows",
        "capture_selector": '[data-home-tab="workflows"]',
        "expected_text": ["Morning Brief"],
        "actions": [
            {"click_selector": 'button[aria-label="Agent profiles"]'},
            {"wait_for_text": "Research Guide"},
        ],
    })

    assert selected["capture_selector"] == '[data-home-tab="workflows"]'
    assert selected["expected_text"] == []
    assert selected["actions"] == [{"click_selector": 'button[aria-label="Agent profiles"]'}]


def test_capture_publication_atomically_replaces_an_existing_asset(
    tmp_path: Path,
) -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    source = tmp_path / "rendered.png"
    destination = tmp_path / "public" / "surface.png"
    source.write_bytes(b"new image")
    destination.parent.mkdir()
    destination.write_bytes(b"old image")

    capture._publish_capture(source, destination)

    assert destination.read_bytes() == b"new image"
    assert list(destination.parent.glob(".*.tmp")) == []


def test_authorized_real_capture_is_review_only_not_a_public_asset() -> None:
    source = (
        ROOT
        / "scripts"
        / "docs"
        / "capture_real_ui_screenshots.py"
    ).read_text(encoding="utf-8")

    assert "if not real_data:" in source
    assert "_publish_capture(raw_output, output)" in source
    assert "raw_output if real_data else output" in source


def test_buddy_overlay_public_docs_cover_the_complete_user_workflow() -> None:
    buddy = (ROOT / "docs-site" / "docs" / "settings" / "buddy.mdx").read_text(
        encoding="utf-8"
    ).casefold()
    voice_and_buddy = (
        ROOT / "docs-site" / "docs" / "voice-and-buddy" / "index.mdx"
    ).read_text(encoding="utf-8").casefold()
    chat = (ROOT / "docs-site" / "docs" / "chat" / "index.mdx").read_text(
        encoding="utf-8"
    ).casefold()
    readme = (ROOT / "README.md").read_text(encoding="utf-8").casefold()
    combined = "\n".join((buddy, voice_and_buddy))

    for phrase in (
        "always-on-top",
        "open full thread",
        "dock buddy",
        "hide buddy",
        "enter sends",
        "shift+enter",
        "saved draft",
        "simple approvals",
        "complex approvals",
        "stop",
        "windows and macos",
        "browser/server mode",
        "talk and dictate",
    ):
        assert phrase in combined
    assert "/docs/settings/buddy" in chat
    assert "buddy desktop" in readme
    for obsolete in (
        "enable switches decide whether buddy appears",
        "open and close overlay buttons",
        "toggle buddy visibility or reopen the overlay",
        "compact always-on-top desktop overlay",
        "motion clips",
    ):
        assert obsolete not in combined



def test_react_settings_pages_and_home_tabs_have_docs_routes() -> None:
    from scripts.docs.collect_inventory import collect_home_tabs, collect_settings

    # Both collectors raise when the metadata and the React client disagree.
    pages = collect_settings()
    tabs = collect_home_tabs()

    assert {"models", "tools", "access", "data"} <= {page["id"] for page in pages}
    assert {"overview", "workflows", "knowledge", "monitor"} <= {tab["id"] for tab in tabs}
    assert all(page["description"] and page["docs_route"].startswith("/docs/") for page in pages)
    assert all(tab["title"] and tab["docs_route"].startswith("/docs/") for tab in tabs)
    assert all((ROOT / tab["source"]).is_file() for tab in tabs)


def test_the_settings_reference_opens_each_row_where_the_apps_own_search_does() -> None:
    """An Apps row is in the Advanced view (settingsRowHref): a link to the plain page lands on the list."""
    from scripts.docs.collect_inventory import _settings_model, collect_settings_controls

    own_page = {(row["leaf"], row["anchor"]): row["href"] for row in _settings_model()["rows"] if row.get("href")}
    routes = {(row["page_id"], row["anchor"]): row["app_route"] for row in collect_settings_controls()}

    assert any(page == "apps" and key not in own_page for key in routes for page in [key[0]])
    for (page, anchor), route in routes.items():
        if (page, anchor) in own_page:
            assert route == f"/app-v2{own_page[page, anchor]}"  # a row that is its own page opens it
        elif page == "apps":
            assert route == f"/app-v2/settings/apps?view=advanced#{anchor}"
        else:
            assert route == f"/app-v2/settings/{page}#{anchor}"


def test_validator_rejects_fake_docs_screenshot_route(monkeypatch) -> None:
    import scripts.docs.validate_public_docs as validator

    original = validator._load_yaml

    def fake_load(path: Path):
        data = original(path)
        if path.name == "screenshots.yml":
            data = json.loads(json.dumps(data))
            first = next(iter(data["screenshots"].values()))
            first["route"] = "/docs-mode/surface/fake"
        return data

    monkeypatch.setattr(validator, "_load_yaml", fake_load)
    assert any("forbidden fake docs route" in error for error in validator.validate())


def _validate_with_projects_page(monkeypatch, **changes) -> list[str]:
    import scripts.docs.validate_public_docs as validator

    original = getattr(validator._load_yaml, "__wrapped__", validator._load_yaml)

    def fake_load(path: Path):
        data = original(path)
        if path.name in {"screenshots.yml", "screenshot_policies.yml"}:
            data = json.loads(json.dumps(data))
            shot = data["screenshots"]["projects-page"]
            for key, value in changes.get(path.name, {}).items():
                if value is None:
                    shot.pop(key, None)
                else:
                    shot[key] = value
        return data

    fake_load.__wrapped__ = original  # A later call in the same test starts from the real files again.
    monkeypatch.setattr(validator, "_load_yaml", fake_load)
    return validator.validate()


def test_a_cropped_screenshot_must_be_automated_and_name_what_it_shows(monkeypatch) -> None:
    assert not any("projects-page" in error for error in _validate_with_projects_page(monkeypatch))

    without_selector = _validate_with_projects_page(monkeypatch, **{"screenshots.yml": {"crop_selector": None}})
    assert any("Cropped screenshot projects-page must be automated" in error for error in without_selector)
    at_window_size = _validate_with_projects_page(
        monkeypatch, **{"screenshot_policies.yml": {"dimension_policy": None}}
    )
    assert any("needs dimension_policy cropped" in error for error in at_window_size)


def test_a_cropped_image_may_be_any_size_above_the_minimum(tmp_path: Path) -> None:
    from PIL import Image

    import scripts.docs.capture_real_ui_screenshots as capture

    def errors_for(size: tuple[int, int]) -> list[str]:
        path = tmp_path / f"{size[0]}x{size[1]}.png"
        Image.effect_noise(size, 64).convert("RGB").save(path)
        return capture._validate_image(path, {"viewport": "desktop", "dimension_policy": "cropped"})

    assert not any("dimension" in error for error in errors_for((1504, 1006)))
    assert any("below the desktop minimum" in error for error in errors_for((1200, 700)))


def test_the_crop_covers_every_match_with_its_margin_inside_the_window() -> None:
    import scripts.docs.capture_real_ui_screenshots as capture

    class Item:
        def __init__(self, box):
            self.box = box

        def bounding_box(self):
            return self.box

    class Page:
        def __init__(self, boxes):
            self.boxes = boxes

        def locator(self, _selector):
            return type("Locator", (), {"all": lambda _self: [Item(box) for box in self.boxes]})()

    boxes = [{"x": 100, "y": 20, "width": 300, "height": 200}, {"x": 500, "y": 400, "width": 100, "height": 50}, None]
    clip = capture._crop_clip(Page(boxes), {"crop_selector": ".panel", "crop_margin": 40}, 620, 1080)
    assert clip == {"x": 60.0, "y": 0.0, "width": 560.0, "height": 490.0}
    assert capture._crop_clip(Page(boxes), {}, 620, 1080) is None
    with pytest.raises(RuntimeError, match="matched nothing visible"):
        capture._crop_clip(Page([None]), {"crop_selector": ".gone"}, 620, 1080)


def test_validator_allows_the_home_install_folders_but_not_the_checkouts_private_one() -> None:
    import scripts.docs.validate_public_docs as validator

    page = validator.DOCS_ROOT / "getting-started" / "example.mdx"
    for allowed in (
        "Installs under `~/.local/share/row-bot` and `~/.local/bin`.",
        "ExecStart=%h/.local/bin/row-bot serve",
        'export PATH="$HOME/.local/bin:$PATH"',
    ):
        assert validator._scan_text(page, allowed) == []
    for refused in (
        "See .local/plans/install-update-5.2/PLAN.md.",
        "Open D:\\src\\row-bot\\.local\\notes.",
        "The repo's row-bot/.local/ folder.",
    ):
        assert any("references .local" in error for error in validator._scan_text(page, refused))


def test_public_docs_metadata_validates() -> None:
    assert validate() == []


def test_the_docs_home_names_the_release_the_app_reports() -> None:
    # scripts/cut_release.py stamps this line with the release; never typed by hand.
    version = re.search(r'__version__ = "([^"]+)"',
                        (ROOT / "src" / "row_bot" / "version.py").read_text(encoding="utf-8")).group(1)
    home = (ROOT / "docs-site" / "docs" / "index.mdx").read_text(encoding="utf-8")

    assert f"These pages describe Row-Bot {version}." in home.splitlines()
