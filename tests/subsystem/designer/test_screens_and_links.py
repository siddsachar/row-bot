"""Designs with screens: which chats get the tools for them, and links that work in the exported page."""

from __future__ import annotations

import base64
import html as html_text
import json
import re

import pytest
from bs4 import BeautifulSoup

from row_bot.designer import export, publish, session, tool
from row_bot.designer.prompt import build_designer_guide
from row_bot.designer.state import DESIGNER_MODES, BrandConfig, DesignerPage, DesignerProject

pytestmark = pytest.mark.subsystem
SCREEN_TOOLS = {"designer_add_screen", "designer_link_screens", "designer_set_interaction",
                "designer_preview_screen", "designer_reorder_routes"}
WITH_SCREENS = {"landing", "app_mockup", "storyboard"}


def _design(mode: str = "landing", names: tuple[str, ...] = ("Home", "Plans", "Contact")) -> DesignerProject:
    return DesignerProject(id="site", name="Orbit", mode=mode, pages=[DesignerPage(
        title=name, route_id=name.lower(),
        html=f"<html><head><style>.{name} {{ color: red }}</style></head><body><h1>{name}</h1>"
             "<button id='go'>Go</button></body></html>") for name in names])


@pytest.fixture
def chats(monkeypatch):
    """Two chats, each with its own design; ``chats["now"]`` is the one that runs."""
    from row_bot import agent, threads

    designs = {f"chat-{mode}": _design(mode) for mode in DESIGNER_MODES}
    state = {"now": "", "designs": designs}
    monkeypatch.setattr(agent, "get_current_thread_id", lambda: state["now"])
    monkeypatch.setattr(threads, "_get_thread_project_id", lambda _thread: "")
    monkeypatch.setattr(session, "_active_projects_by_key", designs)
    monkeypatch.setattr(session, "_undo_stacks_by_key", {})
    monkeypatch.setattr(session, "_ui_active_key", None)
    monkeypatch.setattr(tool, "get_active_project", lambda: designs.get(state["now"]))
    return state


def _offered() -> set[str]:
    return {item.name for item in tool.DesignerTool().as_langchain_tools()}


@pytest.mark.parametrize("mode", sorted(DESIGNER_MODES))
def test_a_chat_has_the_screen_tools_only_when_its_own_design_has_screens(chats, monkeypatch, mode):
    chats["now"] = f"chat-{mode}"
    for opened in (None, "chat-landing", "chat-deck"):  # Whatever a window shows.
        monkeypatch.setattr(session, "_ui_active_key", opened)
        offered = _offered()
        assert (offered & SCREEN_TOOLS) == (SCREEN_TOOLS if mode in WITH_SCREENS else set())
        assert ("designer_move_page" in offered) is (mode not in WITH_SCREENS)
    chats["now"] = "chat-with-no-design"
    assert _offered() == set()


@pytest.mark.parametrize("mode", sorted(DESIGNER_MODES))
def test_the_guide_names_only_tools_the_chat_has(chats, mode):
    chats["now"] = f"chat-{mode}"
    offered = _offered()
    assert set(re.findall(r"designer_[a-z_]+", build_designer_guide(mode))) <= offered

    on_block = offered - tool.DesignerTool().destructive_tool_names
    listed = set(re.findall(r"^- (designer_\w+):", build_designer_guide(mode, offered=on_block.__contains__), re.M))
    assert "designer_delete_page" not in listed and "designer_set_pages" in listed


@pytest.fixture
def site(tmp_path, monkeypatch):
    """One saved design with three screens, worked on by the running chat."""
    from tests.subsystem.designer.test_designer_project_concurrency import _isolate_storage

    storage = _isolate_storage(tmp_path, monkeypatch)
    storage.save_project(_design())
    project = storage.load_project("site")
    monkeypatch.setattr(tool, "_require_project", lambda: project)
    monkeypatch.setattr(tool, "_pre_mutate", lambda _project, label="": None)
    return project


def test_a_link_leads_to_the_screen_as_its_page_has_it_and_an_element_has_one(site):
    assert "→ navigate to 'plans'" in tool._link_screens("HOME", "#go", "Plans", transition="slide_left")
    assert 'data-row-bot-action="navigate:plans"' in site.pages[0].html
    assert 'data-row-bot-transition="slide_left"' in site.pages[0].html

    tool._link_screens("home", "#go", "contact")
    assert 'data-row-bot-action="navigate:contact"' in site.pages[0].html
    assert "data-row-bot-transition" not in site.pages[0].html
    assert [(item.source_route, item.target) for item in site.interactions] == [("home", "contact")]
    assert tool._set_interaction("home", "#go", "toggle_state").startswith("Error: toggle_state needs a target")


def test_a_screen_that_isnt_there_is_answered_with_the_ones_that_are(site):
    there = "not found. The screens are 'home' (Home), 'plans' (Plans), 'contact' (Contact)."
    for answer in (tool._link_screens("home", "#go", "thank-you"), tool._link_screens("start", "#go", "plans"),
                   tool._set_interaction("home", "#go", "navigate", "thank-you"),
                   tool._set_interaction("start", "#go", "navigate", "plans"), tool._preview_screen("thank-you"),
                   tool._reorder_routes(["home", "plans", "thank-you"])):
        assert answer.startswith("Error: ") and answer.endswith(there)


@pytest.mark.parametrize("mode", ["landing", "deck"])
def test_a_new_page_and_the_project_name_the_routes_links_use(site, mode):
    site.mode = mode
    added = tool._add_page("<html><body><h1>Thanks</h1></body></html>", "Thank you")
    listed = [page.get("route_id") for page in json.loads(tool._get_project())["pages"]]
    if mode == "deck":  # Its pages aren't linked.
        assert "route_id" not in added and set(listed) == {None}
        return
    assert listed == [page.route_id for page in site.pages] and f"route_id='{listed[-1]}'" in added
    assert tool._link_screens("home", "#go", listed[-1]).startswith("Linked ")


def test_reordering_never_drops_a_screen(site):
    assert tool._reorder_routes(["home", "home", "plans"]).startswith("Error: route_ids must name each of the 3")
    assert [page.route_id for page in site.pages] == ["home", "plans", "contact"]
    tool._reorder_routes(["contact", "home", "plans"])
    assert [page.route_id for page in site.pages] == ["contact", "home", "plans"]


# ── The exported page ───────────────────────────────────────────────────────


def _link(design: DesignerProject, **links: str) -> DesignerProject:
    for page in design.pages:
        if page.route_id in links:
            page.html = page.html.replace("id='go'", f"id='go' data-row-bot-action='navigate:{links[page.route_id]}'")
    return design


def _routes(html: str) -> list[str]:
    return [part["data-row-bot-route"] for part in BeautifulSoup(html, "html.parser").select(
        "section[data-row-bot-route-host]")]


@pytest.mark.parametrize("strict", [False, True], ids=["from a chat", "from the panel"])
def test_an_exported_design_with_links_is_the_screens_with_designers_own_script(strict):
    from row_bot.designer.runtime.loader import runtime_script_csp_source

    design = _link(_design(), home="plans", plans="contact")
    design.active_page = 2  # What the panel shows now is not where the page starts.
    design.pages[0].html = design.pages[0].html.replace("</body>", "<script>stolen()</script></body>")
    if strict:
        with export.strict_export(lambda: None):
            html = export.build_html_export(design).decode()
    else:
        html = export.build_html_export(design).decode()

    assert _routes(html) == ["home", "plans", "contact"] and '"initial": "home"' in html
    assert "<iframe" not in html and "stolen()" not in html
    assert f"script-src {runtime_script_csp_source()}" in html_text.unescape(html)
    assert "Screens</summary>" not in html, "every screen is reached by a link"


PRECONNECT = '<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'


@pytest.mark.parametrize("asked, stays", [
    ("family=Inter:wght@400;700&amp;display=swap", False),
    ("family=Inter&amp;family=Fixture+Unknown", True),  # One of them is nowhere in the file.
])
def test_an_exported_page_asks_google_only_for_a_font_it_doesnt_have(asked, stays):
    design = _link(_design(), home="plans", plans="contact")
    design.brand = BrandConfig(heading_font="Inter", body_font="Inter")
    for page in design.pages:
        page.html = page.html.replace("<head>", f'<head>{PRECONNECT}<link href="https://fonts.googleapis.com/css2?{asked}" '
                                                'rel="stylesheet"><link rel="stylesheet" href="https://example.com/a.css">')
    html = export.build_html_export(design).decode()

    asks = {link["href"] for link in BeautifulSoup(html, "html.parser").find_all("link", href=True)}
    assert "data:font/woff2" in html and "https://example.com/a.css" in asks
    assert any("fonts.g" in href for href in asks) is stays
    assert (f"https://fonts.googleapis.com/css2?{html_text.unescape(asked)}" in asks) is stays


def test_screens_no_link_leads_to_are_in_a_menu():
    html = export.build_html_export(_link(_design(), home="plans")).decode()

    menu = html[html.index("Screens</summary>"):html.index("</details>")]
    assert re.findall(r'navigate:(\w+)"[^>]*>(\w+)<', menu) == [
        ("home", "Home"), ("plans", "Plans"), ("contact", "Contact")]


def test_an_app_mockup_exports_in_its_phone_and_other_designs_as_their_pages():
    phone = export.build_html_export(_link(_design("app_mockup"), home="plans", plans="contact")).decode()
    screen = base64.b64decode(re.search(r'base64,([^"]+)"', phone).group(1)).decode()
    assert _routes(screen) == ["home", "plans", "contact"] and 'sandbox="allow-scripts"' in phone

    for design in (_design("deck"), _design("storyboard")):  # Nothing to press: every page is there to see.
        html = export.build_html_export(design).decode()
        assert html.count("<iframe srcdoc=") == 3 and "<script" not in html


@pytest.mark.parametrize("build", [export.build_html_export, publish.build_publish_bytes])
def test_only_the_pages_asked_for_are_exported_or_published(build):
    html = build(_link(_design(), home="plans", plans="contact"), "2-3").decode()
    assert _routes(html) == ["plans", "contact"] and "<h1>Home</h1>" not in html
