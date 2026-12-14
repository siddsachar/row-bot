"""/published: every published deck is served sandboxed, in an opaque origin.

A deck is generated HTML with script on the app's own origin. Unsandboxed, it could script a
Row-Bot window it opened, or its opener, and press Approve there. Sandboxed with scripts only,
it runs as an opaque origin and still works: decks carry their fonts, pictures and routes.
"""
from __future__ import annotations

import pytest
from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.testclient import TestClient

from row_bot.designer import publish, storage
from row_bot.designer.state import DESIGNER_MODES
from tests.subsystem.designer.test_client_sharing import channels, execute, isolated, project, renderer  # noqa: F401

pytestmark = pytest.mark.subsystem


@pytest.mark.parametrize("mode", sorted(DESIGNER_MODES))
def test_a_published_deck_is_served_sandboxed_with_scripts_only(project, channels, mode):
    project.mode = mode
    storage.save_project(project)
    assert execute(project, {"action": "publish"}).status == "published"
    client = TestClient(Starlette(routes=[Mount("/published", publish.published_files())]))

    served = client.get(f"/published/{project.id}.html")

    assert served.status_code == 200
    assert served.content == (publish.PUBLISHED_DIR / f"{project.id}.html").read_bytes()
    assert served.headers["content-type"].startswith("text/html")
    # Scripts run; the origin is opaque (no allow-same-origin), and no window opens (no allow-popups).
    assert served.headers["content-security-policy"] == "sandbox allow-scripts"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.headers["referrer-policy"] == "no-referrer"
