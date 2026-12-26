"""A design page fills its frame: no browser default margin, so no scroll bars on a page that fits.

A page saved without its own margin reset (an agent's bare fragment, say) kept the browser's 8px
body margin, so a 1920x1080 slide became a 1928x1096 document in its 1920x1080 frame and showed
both scroll bars in Preview, Edit and Present, and the same offset in exports. Every page now
starts with a margin rule in a cascade layer of its own, added when it is drawn and never saved.
"""

from __future__ import annotations

import re

import pytest
from bs4 import BeautifulSoup

from row_bot.designer import client_editing as editing, client_service as service, history, storage
from row_bot.designer.preview import isolate_preview_html, render_multi_route_html, render_page_html
from row_bot.designer.state import DesignerPage, DesignerProject
from tests.subsystem.designer.test_client_artifact import isolated as _isolated

isolated = _isolated
pytestmark = pytest.mark.subsystem

SLIDE = '<section style="width:1920px;height:1080px;background:#0f172a"><h1>Welcome</h1></section>'
BASE = re.compile(r"@layer\s+row-bot-base\s*\{\s*html\s*,\s*body\s*\{\s*margin\s*:\s*0\s*;?\s*\}\s*\}")


def _project(*pages: str, mode: str = "deck") -> DesignerProject:
    return DesignerProject(
        name="Margins", mode=mode,
        pages=[DesignerPage(title=f"Page {i + 1}", route_id=f"page-{i + 1}", html=html) for i, html in enumerate(pages)],
    )


def _render(html: str) -> str:
    project = _project(html)
    return render_page_html(project, project.pages[0].html, page_index=0)


def _styles(html: str) -> list[str]:
    return [style.get_text() for style in BeautifulSoup(html, "html.parser").find_all("style")]


def _base_count(html: str) -> int:
    return sum(bool(BASE.search(css)) for css in _styles(html))


def test_a_bare_fragment_page_starts_with_the_base_margin_rule():
    styles = _styles(_render(SLIDE))

    assert styles and BASE.search(styles[0])


def test_the_frame_receives_it_through_the_preview_isolation():
    project = _project(SLIDE)
    markup = isolate_preview_html(render_page_html(project, project.pages[0].html, page_index=0))

    assert _base_count(markup) == 1


def test_every_export_keeps_it_whole():
    from row_bot.designer import export

    project = _project(SLIDE)
    exported = export._offline_export_html(render_page_html(project, project.pages[0].html, page_index=0), project)

    assert _base_count(exported) == 1


def test_it_is_layered_so_every_margin_the_page_sets_wins():
    # A rule in a layer loses to every unlayered rule, inline styles included, and to layers declared
    # after it; ours is declared first, so the page's own margin wins in all its forms.
    page = (
        "<!DOCTYPE html><html><head><style>@layer theme{body{margin:12px}}</style>"
        "<style>body{margin:24px}</style></head>"
        f'<body style="margin:4px">{SLIDE}</body></html>'
    )
    rendered = _render(page)
    styles = _styles(rendered)
    base = next(i for i, css in enumerate(styles) if BASE.search(css))

    assert base == 0
    assert all("margin:0" not in "".join(css.split()) for css in styles if not BASE.search(css))
    assert 'style="margin:4px"' in rendered


@pytest.mark.parametrize("page", [
    f"<!DOCTYPE html><html><body>{SLIDE}</body></html>",
    f"<!doctype html>\n<html lang='en'><head><meta charset='utf-8'></head><body>{SLIDE}</body></html>",
    f"<!DOCTYPE html>{SLIDE}",
])
def test_a_doctype_stays_first(page):
    rendered = _render(page)

    assert rendered.lstrip().lower().startswith("<!doctype html>")  # never pushed into quirks mode
    assert _base_count(rendered) == 1


def test_a_head_with_a_base_or_policy_tag_still_gets_it_first():
    # A page's own <base> and policy tags are taken out before it is drawn (the sanitizer, as
    # before), so neither can redirect or block the rule; the rule still comes first in the head.
    page = (
        '<!DOCTYPE html><html><head><meta charset="utf-8"><base href="https://example.invalid/">'
        "<meta http-equiv=\"Content-Security-Policy\" content=\"style-src 'self'\">"
        f"<style>h1{{color:red}}</style></head><body>{SLIDE}</body></html>"
    )
    rendered = _render(page)
    head = BeautifulSoup(rendered, "html.parser").head
    children = [child for child in head.children if getattr(child, "name", None)]

    assert rendered.lstrip().lower().startswith("<!doctype html>")
    assert children[0].name == "style" and BASE.search(children[0].get_text())
    assert head.find("base") is None and head.find("meta", attrs={"http-equiv": True}) is None
    assert any("color:red" in css for css in _styles(rendered))


def test_a_page_taller_than_its_frame_is_not_cut_off():
    rendered = _render('<section style="width:1920px;height:3000px">A long page</section>')
    base = next(css for css in _styles(rendered) if BASE.search(css))

    assert "overflow" not in base and "height" not in base


def test_drawing_a_page_again_never_adds_it_twice():
    once = _render(SLIDE)
    project = _project(once)

    assert _base_count(render_page_html(project, once, page_index=0)) == 1


def test_pages_drawn_together_share_one_rule_first_in_the_head():
    project = _project(SLIDE, "<!DOCTYPE html><html><head><style>body{margin:24px}</style></head>"
                       f"<body>{SLIDE}</body></html>", mode="landing")
    html = render_multi_route_html(project)
    head = BeautifulSoup(html, "html.parser").head
    head_styles = [style.get_text() for style in head.find_all("style")]

    assert BASE.search(head_styles[0])
    assert sum(bool(BASE.search(css)) for css in head_styles) == 1
    assert any("24px" in css for css in head_styles[1:])


@pytest.fixture
def saved_project(isolated, monkeypatch):
    monkeypatch.setattr(history, "HISTORY_DIR", isolated / "history")
    project = service.create_deck("margins", service.DeckSetup())
    project.pages[0].html = SLIDE
    storage.save_project(project)
    return project


def test_editing_and_saving_twice_never_stores_or_stacks_it(saved_project):
    preview = service.read_preview(saved_project.id)
    assert _base_count(preview.html) == 1

    current = saved_project
    for words in ("Hello", "Hello again"):
        view = editing.read_editing(current.id)
        heading = next(element for element in view.elements if element.tag == "h1")
        current = editing.apply_edit(current.id, expected_revision=view.resource_revision, operation="text",
                                     page_id=view.page_id, element_id=heading.id, text=words)
        stored = storage.load_project(current.id).pages[0].html
        assert "row-bot-base" not in stored
        assert _base_count(service.read_preview(current.id).html) == 1

    assert "Hello again" in storage.load_project(current.id).pages[0].html
    for snapshot in history.list_snapshots(current.id):
        assert "row-bot-base" not in str(snapshot)
