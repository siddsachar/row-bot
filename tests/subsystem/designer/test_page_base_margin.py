"""A design page fills its frame: no browser default margin, so no scroll bars on a page that fits.

A page saved without its own margin reset (an agent's bare fragment, say) kept the browser's 8px
body margin, so a 1920x1080 slide became a 1928x1096 document in its 1920x1080 frame and showed
both scroll bars in Preview, Edit and Present, and the same offset in exports.
"""

from __future__ import annotations

from bs4 import BeautifulSoup

from row_bot.designer.preview import isolate_preview_html, render_page_html
from row_bot.designer.state import DesignerPage, DesignerProject

SLIDE = '<section style="width:1920px;height:1080px;background:#0f172a">Welcome</section>'


def _project(html: str) -> DesignerProject:
    return DesignerProject(name="Margins", mode="deck", pages=[DesignerPage(title="One", html=html)])


def _render(html: str) -> str:
    project = _project(html)
    return render_page_html(project, project.pages[0].html, page_index=0)


def _style_texts(html: str) -> list[str]:
    return [style.get_text() for style in BeautifulSoup(html, "html.parser").find_all("style")]


def _resets_body_margin(css: str) -> bool:
    compact = "".join(css.split()).lower()
    return "body" in compact.split("{")[0] and "margin:0" in compact


def test_a_bare_fragment_page_starts_with_no_body_margin():
    styles = _style_texts(_render(SLIDE))

    assert styles, "the page gets no style at all"
    assert _resets_body_margin(styles[0])


def test_the_frame_receives_the_reset_too():
    project = _project(SLIDE)
    markup = isolate_preview_html(render_page_html(project, project.pages[0].html, page_index=0))

    assert any(_resets_body_margin(css) for css in _style_texts(markup))


def test_an_authors_own_body_margin_still_wins():
    page = (
        "<!DOCTYPE html><html><head><style>body{margin:24px}</style></head>"
        f"<body>{SLIDE}</body></html>"
    )
    styles = _style_texts(_render(page))
    base = next(i for i, css in enumerate(styles) if _resets_body_margin(css))
    author = next(i for i, css in enumerate(styles) if "24px" in css)

    assert base < author  # later wins at equal specificity


def test_a_full_document_keeps_its_doctype_first():
    page = f"<!DOCTYPE html><html><body>{SLIDE}</body></html>"
    rendered = _render(page)

    assert rendered.lstrip().lower().startswith("<!doctype html>")  # never pushed into quirks mode
    assert any(_resets_body_margin(css) for css in _style_texts(rendered))


def test_a_page_taller_than_its_frame_is_not_cut_off():
    tall = '<section style="width:1920px;height:3000px">A long page</section>'
    styles = _style_texts(_render(tall))

    assert any(_resets_body_margin(css) for css in styles)
    for css in styles:
        if _resets_body_margin(css):
            assert "overflow" not in css and "height" not in css
