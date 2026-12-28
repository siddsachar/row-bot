"""A chat and the person change the same design in turn: nothing is refused for being old, and nothing is lost."""

from __future__ import annotations

import json

import pytest

from row_bot.designer import client_editing, history, session, storage, tool
from row_bot.designer.client_service import ArtifactError
from row_bot.designer.state import DesignerAsset, DesignerPage, DesignerProject
from tests.subsystem.designer.test_client_artifact import isolated as _isolated

isolated = _isolated
pytestmark = pytest.mark.subsystem

IMAGE = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
         b"\x00\x00\x00\rIDATx\x9cc\xf8\xcf\xc0\xf0\x1f\x00\x05\x00\x01\xff\x89\x99=\x1d\x00\x00\x00\x00IEND\xaeB`\x82")


def _page(name: str) -> str:
    return (f"<!doctype html><html><head><style>:root {{ --primary: #111111; }}</style></head><body><h1 id='top'>{name}</h1>"
            f"<p id='price'>{name} from 10</p><div id='box'>Box</div>"
            "<div data-row-bot-id='pic' data-row-bot-kind='uploaded-image'>"
            "<img src='asset://pic' data-asset-id='pic' alt='Pic'></div></body></html>")


class Design:
    """One saved design, with the chats and the person that change it."""

    def __init__(self, monkeypatch, tmp_path):
        self.chat = "chat-a"
        from row_bot import agent, threads

        monkeypatch.setattr(agent, "get_current_thread_id", lambda: self.chat)
        monkeypatch.setattr(threads, "_get_thread_project_id", lambda _thread: "design-1")
        for name in ("_active_projects_by_key", "_undo_stacks_by_key", "_seen_by_key"):
            monkeypatch.setattr(session, name, {})
        monkeypatch.setattr(session, "_ui_active_key", None)
        monkeypatch.setattr(history, "HISTORY_DIR", tmp_path / "history")
        project = DesignerProject(id="design-1", name="Mugs", pages=[
            DesignerPage(title=name, html=_page(name), route_id=name.lower()) for name in ("Cover", "Shop", "End")])
        asset = DesignerAsset(id="pic", kind="uploaded-image", label="Pic", filename="pic.png", mime_type="image/png")
        asset.stored_name = storage.save_asset_bytes(project.id, asset.id, asset.filename, IMAGE)
        project.assets.append(asset)
        storage.save_project(project)

    def saved(self) -> DesignerProject:
        project = storage.load_project("design-1")
        assert project is not None
        return project

    def texts(self) -> list[str]:
        return [page.html for page in self.saved().pages]

    def starts_turn(self, chat: str = "chat-a") -> str:
        """What a turn is told of the design as it begins."""
        from row_bot.designer.prompt import build_designer_state_parts

        self.chat = chat
        project = session.get_active_project()
        parts = build_designer_state_parts(project)
        session.mark_pages_listed(project)
        return parts["pages"]

    def types_by_hand(self, old: str, new: str, page: str = "cover") -> None:
        """The person double-clicks *old* on a page and types *new*."""
        view = client_editing.read_editing("design-1", page_id=page)
        element = next(item for item in view.elements if item.text == old)
        client_editing.apply_edit("design-1", expected_revision=view.resource_revision, operation="text",
                                  page_id=page, element_id=element.id, text=new)

    def panel(self, **change) -> None:
        client_editing.apply_edit("design-1", expected_revision=self.saved().updated_at, **change)


@pytest.fixture
def design(isolated, monkeypatch, tmp_path):
    return Design(monkeypatch, tmp_path)


@pytest.fixture
def picture(tmp_path):
    path = tmp_path / "new.png"
    path.write_bytes(IMAGE)
    return str(path)


WRITES = {
    "designer_update_page": dict(index=0, append_html="<section>More</section>"),
    "designer_add_page": dict(html=_page("Extra"), title="Extra", index=1),
    "designer_delete_page": dict(index=1),
    "designer_move_page": dict(from_index=0, to_index=2),
    "designer_insert_component": dict(component_name="hero_callout", page_index=0),
    "designer_set_brand": dict(primary_color="#8a3b12"),
    "designer_rename_project": dict(name="Autumn mugs"),
    "designer_resize_project": dict(aspect_ratio="1:1"),
    "designer_insert_image": dict(image_source="PICTURE", page_index=0),
    "designer_insert_video": dict(video_source="PICTURE", page_index=0),
    "designer_move_image": dict(page_index=0, image_ref="pic", position="top"),
    "designer_replace_image": dict(image_ref="pic", image_source="PICTURE", page_index=0),
    "designer_remove_image": dict(image_ref="pic", page_index=0),
    "designer_move_element": dict(page_index=0, selector="#box", position="top"),
    "designer_duplicate_element": dict(page_index=0, selector="#box"),
    "designer_restyle_element": dict(page_index=0, selector="#price", style_updates="color: red"),
    "designer_refine_text": dict(page_index=0, tag="h1", old_text="Cover", action="shorten"),
    "designer_generate_notes": dict(page_index=0),
    "designer_add_chart": dict(chart_type="bar", data_csv="a,b\nx,1", page_index=0),
    "designer_set_mode": dict(mode="document"),
}


@pytest.fixture
def made(monkeypatch):
    """Fake models and renderers; ``made["meanwhile"]`` runs while one of them works."""
    from row_bot.designer import ai_content

    state: dict = {"meanwhile": lambda: None}

    def answer(value):
        def run(*_args, **_kwargs):
            state["meanwhile"]()
            return value
        return run

    monkeypatch.setattr(ai_content, "refine_text", answer("Short"))
    monkeypatch.setattr(ai_content, "generate_speaker_notes", answer("Say hello."))
    monkeypatch.setattr(ai_content, "build_chart_png", answer(IMAGE))
    monkeypatch.setattr(ai_content, "generate_image_bytes", answer((IMAGE, "image/png")))
    monkeypatch.setattr(ai_content, "_call_video_tool_and_collect_bytes", answer((b"clip", {"filename": "clip.mp4"})))
    monkeypatch.setattr(ai_content, "_extract_video_poster_bytes", lambda _data: (IMAGE, "image/png"))
    return state


@pytest.mark.parametrize("name", sorted(WRITES))
def test_a_chat_changes_the_design_after_a_hand_edit(design, made, picture, name):
    args = {key: picture if value == "PICTURE" else value for key, value in WRITES[name].items()}
    tools = {item.name: item for item in tool.DesignerTool().as_langchain_tools()}
    design.starts_turn()
    assert not tools["designer_restyle_element"].invoke(
        dict(page_index=2, selector="#price", style_updates="color: blue")).startswith("Error")
    design.types_by_hand("Cover from 10", "Cover from 12, typed by hand")

    before = design.saved()
    answer = tools[name].invoke(args)

    assert not answer.startswith("Error"), answer
    after = design.saved()
    assert after.updated_at != before.updated_at
    assert sum("Cover from 12, typed by hand" in html for html in design.texts()) == 1
    assert any("color: blue" in html or "color:blue" in html for html in design.texts())
    # Undoing the chat's change goes back to the design with the hand edit in it.
    newest = client_editing.read_editing("design-1").history[0]
    assert newest.author == "agent"
    client_editing.apply_edit("design-1", expected_revision=after.updated_at, operation="restore",
                              snapshot_id=newest.id)
    assert design.texts() == [page.html for page in before.pages]


@pytest.mark.parametrize("call", [
    lambda: tool._add_screen("Contact"),
    lambda: tool._link_screens("shop", "#box", "end"),
    lambda: tool._set_interaction("shop", "#box", "toggle_state", "open"),
    lambda: tool._preview_screen("end"),
    lambda: tool._reorder_routes(["end", "shop", "cover"]),
])
def test_screen_tools_keep_a_hand_edit(design, call):
    design.starts_turn()
    tool._set_mode("landing")
    design.types_by_hand("Cover from 10", "Typed by hand")

    answer = call()

    assert not answer.startswith("Error"), answer
    assert sum("Typed by hand" in html for html in design.texts()) == 1


@pytest.mark.parametrize("rewrite", [
    lambda html: tool._update_page(0, html=html),
    lambda html: tool._update_page(0, html=html, title="Cover", notes="Hello"),
    lambda html: tool._set_pages([{"html": html, "title": "Cover"}]),
])
def test_a_whole_page_is_not_written_over_a_hand_edit_the_chat_has_not_read(design, rewrite):
    design.starts_turn()
    json.loads(tool._get_page_html(0))
    design.types_by_hand("Cover from 10", "Typed by hand")
    before = design.saved().to_dict()
    versions = client_editing.read_editing("design-1").history_count

    refused = rewrite(_page("Cover"))

    assert refused.startswith("Error: nothing was changed.") and "by hand" in refused
    assert "designer_get_page_html" in refused and '0 "Cover"' in refused
    assert design.saved().to_dict() == before
    assert client_editing.read_editing("design-1").history_count == versions

    current = json.loads(tool._get_page_html(0))["html"]
    assert "Typed by hand" in current
    assert not rewrite(current.replace("Box", "Bigger box")).startswith("Error")
    assert "Typed by hand" in design.texts()[0] and "Bigger box" in design.texts()[0]


def test_both_orders_in_one_turn(design):
    design.starts_turn()
    # The person first, then the chat; then the person over the chat's change, then the chat again.
    design.types_by_hand("Cover from 10", "By hand 1")
    first = tool._restyle_element(0, selector="#top", style_updates="color: red")
    design.types_by_hand("Box", "By hand 2")
    second = tool._restyle_element(0, selector="#top", style_updates="font-size: 40px")

    assert not first.startswith("Error") and not second.startswith("Error")
    assert "changed by someone else" in first and "by hand" in first
    html = design.texts()[0]
    assert all(part in html for part in ("By hand 1", "By hand 2", "red", "40px"))
    # A change made on top of an unread one doesn't count as having read it.
    assert tool._update_page(0, html=_page("Cover")).startswith("Error: nothing was changed.")


def test_a_turn_is_told_which_pages_were_changed_by_hand(design):
    assert "since you last read it" not in design.starts_turn()
    design.types_by_hand("Shop from 10", "Typed by hand", page="shop")

    lines = design.starts_turn().splitlines()

    assert [line for line in lines if "changed by hand since you last read it" in line] == [
        '  1: "Shop" · changed by hand since you last read it']
    tool._get_page_html(1)
    assert "since you last read it" not in design.starts_turn()


def test_two_chats_on_one_design_build_on_each_other(design):
    design.starts_turn("chat-a")
    design.starts_turn("chat-b")
    design.chat = "chat-a"
    assert not tool._update_page(0, html=_page("Cover").replace("Box", "From chat A")).startswith("Error")

    design.chat = "chat-b"
    refused = tool._update_page(0, html=_page("Cover"))
    assert refused.startswith("Error: nothing was changed.") and "in another conversation" in refused
    assert not tool._restyle_element(0, selector="#top", style_updates="color: red").startswith("Error")

    design.chat = "chat-a"
    assert not tool._update_page(1, html=_page("Shop").replace("Box", "Still chat A")).startswith("Error")
    assert "From chat A" in design.texts()[0] and "red" in design.texts()[0]
    assert "Still chat A" in design.texts()[1]


@pytest.mark.parametrize("call", [
    lambda: tool._delete_page(1),
    lambda: tool._move_page(1, 2),
    lambda: tool._update_page(1, append_html="<p>x</p>"),
    lambda: tool._add_page(_page("One"), "One", index=1),
    lambda: tool._restyle_element(1, selector="#top", style_updates="color: red"),
])
def test_an_index_that_names_another_page_by_now_changes_nothing(design, call):
    design.starts_turn()
    design.panel(operation="page_add", page_id="cover")
    before = design.saved().to_dict()

    # Every call of the step was written with the old list, so each is refused, not only the first.
    for answer in (call(), call()):
        assert answer.startswith("Error: nothing was changed.") and "designer_get_project" in answer
    assert design.saved().to_dict() == before

    assert '"title": "Shop"' in tool._get_project()
    assert tool._delete_page(2).startswith('Deleted page 3: "Shop"')
    assert [page.title for page in design.saved().pages] == ["Cover", "New slide", "End"]


def test_a_blank_page_the_person_added_can_be_filled_at_once(design):
    design.panel(operation="page_add", page_id="cover")
    assert '1: "New slide"' in design.starts_turn()
    assert not tool._update_page(1, html=_page("Prices")).startswith("Error")


def test_new_pages_do_not_drop_a_page_the_person_added(design):
    design.starts_turn()
    design.panel(operation="page_add", page_id="end")

    answer = tool._set_pages([{"html": _page("Only"), "title": "Only"}])

    assert answer.startswith("Error: nothing was changed.") and "designer_get_project" in answer
    assert len(design.saved().pages) == 4


@pytest.mark.parametrize(("call", "kept"), [
    (lambda: tool._generate_image("a mug", 0), "generated-image"),
    (lambda: tool._generate_video("a mug", 0), "video"),
    (lambda: tool._add_chart("bar", "a,b\nx,1", page_index=0), "chart"),
])
def test_what_was_made_meanwhile_lands_on_the_page_as_it_is_now(design, made, call, kept):
    design.starts_turn()

    def meanwhile():
        design.types_by_hand("Cover from 10", "Typed by hand")
        design.panel(operation="page_add", page_id="cover")

    made["meanwhile"] = meanwhile
    answer = call()

    assert not answer.startswith("Error"), answer
    saved = design.saved()
    asset = next(item for item in saved.assets if item.kind == kept)
    assert f"asset://{asset.id}" in saved.pages[0].html and "Typed by hand" in saved.pages[0].html
    assert [page.title for page in saved.pages] == ["Cover", "New slide", "Shop", "End"]


@pytest.mark.parametrize(("call", "kind"), [
    (lambda: tool._generate_image("a mug", 0), "generated-image"),
    (lambda: tool._generate_video("a mug", 0), "video"),
])
def test_a_paid_picture_is_kept_when_its_page_was_removed_meanwhile(design, made, call, kind):
    design.starts_turn()
    made["meanwhile"] = lambda: design.panel(operation="page_delete", page_id="cover")

    answer = call()

    [asset] = [item for item in design.saved().assets if item.kind == kind]
    assert "its page was removed meanwhile" in answer and f"asset://{asset.id}" in answer
    assert storage.load_asset_bytes("design-1", asset.stored_name)
    tool._get_project()
    placed = json.loads(tool._get_page_html(0))["html"].replace("Box", f"<img src='asset://{asset.id}'>")
    assert not tool._update_page(0, html=placed).startswith("Error")


def test_a_paid_picture_is_not_made_for_a_page_that_moved(design, made):
    design.starts_turn()
    design.panel(operation="page_add", page_id="cover")
    made["meanwhile"] = lambda: pytest.fail("a picture was made")

    for _ in range(2):
        assert tool._generate_image_tool("a mug", 1).startswith("Error: nothing was changed.")


def test_refined_text_keeps_an_edit_beside_it_and_leaves_an_edited_text_alone(design, made):
    design.starts_turn()
    made["meanwhile"] = lambda: design.types_by_hand("Cover from 10", "Typed by hand")
    assert not tool._refine_text(0, "h1", "Cover", "shorten").startswith("Error")
    assert "Short" in design.texts()[0] and "Typed by hand" in design.texts()[0]

    made["meanwhile"] = lambda: design.types_by_hand("Shop", "Our shop", page="shop")
    answer = tool._refine_text(1, "h1", "Shop", "shorten")
    assert answer.startswith("Error: nothing was changed.")
    assert "Our shop" in design.texts()[1] and "Short" not in design.texts()[1]


def test_notes_are_not_saved_over_notes_typed_meanwhile(design, made):
    design.starts_turn()
    made["meanwhile"] = lambda: design.panel(operation="page_properties", page_id="cover", notes="My own notes")

    answer = tool._generate_notes(0)

    assert "was changed while its notes were being written" in answer
    assert design.saved().pages[0].notes == "My own notes"


def test_publishing_keeps_an_edit_made_while_it_ran(design, monkeypatch, tmp_path):
    from row_bot.designer import publish
    from row_bot.tools import approval_gate

    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "full")
    monkeypatch.setattr(publish, "PUBLISHED_DIR", tmp_path / "published")

    def base_url(**_kwargs):
        design.types_by_hand("Cover from 10", "Typed by hand")
        return "http://127.0.0.1:1", False

    monkeypatch.setattr(publish, "resolve_publish_base_url", base_url)
    design.starts_turn()

    answer = tool._publish_link()

    assert "changed while it was being published" in answer
    assert design.saved().publish_url and "Typed by hand" in design.texts()[0]


def test_a_removed_design_is_said_in_plain_words(design):
    design.starts_turn()
    (storage.PROJECTS_DIR / "design-1.json").unlink()
    with pytest.raises(ValueError, match="no design to work on"):
        tool._rename_project("New name")


def test_a_hand_edit_begun_before_a_chat_change_is_saved_on_top_of_it(design):
    view = client_editing.read_editing("design-1", page_id="cover")
    typed = next(item for item in view.elements if item.text == "Cover from 10")
    design.starts_turn()
    # The chat adds a section above it, so the text has another place on the page.
    assert not tool._move_element(0, selector="#box", position="top").startswith("Error")

    client_editing.apply_edit("design-1", expected_revision=view.resource_revision, operation="text", page_id="cover",
                              element_id=typed.id, text="Typed by hand", expected_text="Cover from 10")

    html = design.texts()[0]
    assert "Typed by hand" in html and "Cover from 10" not in html
    assert html.index("Box") < html.index("Typed by hand")


@pytest.mark.parametrize("typed_over", [{"expected_text": "Cover from 10"}, {}], ids=["on the page", "in the panel"])
def test_a_hand_edit_does_not_replace_text_the_chat_changed(design, typed_over):
    view = client_editing.read_editing("design-1", page_id="cover")
    typed = next(item for item in view.elements if item.text == "Cover from 10")
    design.starts_turn()
    json.loads(tool._get_page_html(0))
    tool._update_page(0, html=_page("Cover").replace("Cover from 10", "Now 8"))

    with pytest.raises(ArtifactError) as refused:
        client_editing.apply_edit("design-1", expected_revision=view.resource_revision, operation="text",
                                  page_id="cover", element_id=typed.id, text="Typed by hand", **typed_over)
    assert refused.value.code == "resource_revision_conflict"
    assert "Now 8" in design.texts()[0]


def test_pages_a_chat_inserts_have_ids_of_their_own(design):
    design.starts_turn()
    tool._add_page(_page("One"), "One", index=0)
    tool._add_page(_page("Two"), "Two", index=0)

    ids = [page.route_id for page in design.saved().pages]
    assert len(set(ids)) == 5
    assert client_editing.read_editing("design-1").page_count == 5
