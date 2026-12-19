"""Row-Bot's real browser on a local page (F4, F2, N12-A): the conversation's grant opens it and
another conversation's page can't load it; the pane's live picture streams at the pane's size; phone size,
screenshots and a recording work end to end. Loopback only; skipped where no browser runtime is
installed.
"""

from __future__ import annotations

import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import re
import threading
import time
from pathlib import Path

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.slow]

_PAGE = b"""<!doctype html><html><head><title>Local app</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{margin:0;font:16px sans-serif} #tick{font-size:48px} .tall{height:30000px;background:linear-gradient(#fff,#36c)}</style>
</head><body><h1>Local app</h1><input type="password" value="hunter2" style="font-size:40px">
<div id="tick">0</div><div class="tall"></div>
<script>let n=0;setInterval(()=>{document.getElementById('tick').textContent=String(++n)},50)</script>
</body></html>"""


# A sign-in code split into boxes, filled from the paste event's own data (as code pages do); and a plain field.
_CODE = b"""<!doctype html><html><head><title>Enter code</title></head><body>
<div id="code"><input maxlength="1"><input maxlength="1"><input maxlength="1"><input maxlength="1"></div>
<input id="note" style="display:block;width:300px">
<script>
const boxes = Array.from(document.querySelectorAll('#code input'));
boxes[0].addEventListener('paste', (event) => {
  event.preventDefault();
  const text = event.clipboardData.getData('text/plain').replace(/[^A-Z0-9]/gi, '');
  boxes.forEach((box, index) => { box.value = text[index] || ''; });
});
</script></body></html>"""


class _Local(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        # /plain is the same page without its password field.
        body = _PAGE if self.path != "/plain" else _PAGE.replace(b'<input type="password"', b'<input type="text"')
        body = _CODE if self.path == "/code" else body
        body = _FRAMES % self.server.server_address[1] if self.path == "/frames" else body
        body = _INSIDE if self.path == "/inside" else body
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *_args: object) -> None:
        return


@pytest.fixture
def browser(tmp_path, monkeypatch):
    from row_bot.browser import service as browser_service
    from row_bot.browser.recording import encoder_problem
    from row_bot.browser.runtime import check_managed_browser_runtime, check_packaged_browser_runtime

    if browser_service._installed_channel() is None and not (
        check_packaged_browser_runtime().ready or check_managed_browser_runtime().ready
    ):
        pytest.skip("No reviewed browser runtime is installed")
    if encoder_problem():
        pytest.skip("PyAV with H.264 isn't installed")
    monkeypatch.setenv("ROW_BOT_PORT", "8080")
    monkeypatch.setattr(browser_service, "PROFILE_DIR", tmp_path / "profile")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Local)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    session = browser_service.BrowserEngine()
    yield session, f"http://127.0.0.1:{server.server_address[1]}"
    session.close()
    server.shutdown()
    server.server_close()


def _open(session, chat: str, url: str) -> str:
    async def step(tab):
        try:
            await tab.page.goto(url, wait_until="domcontentloaded", timeout=10_000)
        except Exception as exc:
            return "BLOCKED: " + str(exc)[:120]
        return ""

    return session.act(chat, "Open", step).text


def test_the_persons_paste_reaches_the_page_as_its_own_paste(browser):
    """A code split into boxes reads the paste event: typed-in text alone filled one box (30 Oct sign-in)."""
    session, origin = browser
    session.allow_local_address("chat", origin, source="you")
    assert "Enter code" in _open(session, "chat", origin + "/code")

    def value(selector: str) -> str:
        return session._run(lambda: session._chats["chat"].active.page.evaluate(
            "(s) => Array.from(document.querySelectorAll(s)).map((box) => box.value).join('')", selector))

    session._run(lambda: session._chats["chat"].active.page.focus("#code input"))
    assert session.person_input("chat", [{"type": "paste", "text": "AB-12"}])["status"] == "ok"
    assert value("#code input") == "AB12"

    # A field that leaves paste to the browser gets the text as typed.
    session._run(lambda: session._chats["chat"].active.page.focus("#note"))
    session.person_input("chat", [{"type": "paste", "text": "Order 1042, damaged in transit"}])
    assert value("#note") == "Order 1042, damaged in transit"


# A frame from another site, and a sandboxed one drawn small as the design canvas is; each says what was clicked in it.
_FRAMES = b"""<!doctype html><html><head><title>Frames</title></head><body style="margin:0">
<iframe id="other" src="http://localhost:%d/inside" style="position:absolute;left:0;top:0;width:300px;height:200px;border:0"></iframe>
<iframe id="canvas" sandbox="allow-scripts" style="position:absolute;left:0;top:220px;width:1920px;height:1080px;border:0;
transform:scale(.15);transform-origin:top left" srcdoc="<body style='margin:0'><h1 style='margin:400px 800px;width:300px'>Title</h1>
<script>onclick=e=>parent.postMessage('canvas '+e.target.tagName,'*')</script>"></iframe>
<script>window.said=[];addEventListener('message',e=>said.push(e.data))</script></body></html>"""
_INSIDE = b"""<!doctype html><button style="margin:60px 150px">Pay</button>
<script>onclick=e=>parent.postMessage('other '+e.target.tagName,'*')</script>"""


def test_frames_are_laid_out_at_their_own_width_and_take_clicks_whatever_the_panes_scale(browser):
    """At 1x a 300 px frame was laid out at 600 px, and the design canvas took no clicks."""
    session, origin = browser
    session.allow_local_address("chat", origin, source="you")
    session.allow_local_address("chat", origin.replace("127.0.0.1", "localhost"), source="you")
    assert "Frames" in _open(session, "chat", origin + "/frames")
    page = lambda: session._chats["chat"].active.page  # noqa: E731

    def widths() -> list[int]:
        async def read():
            return [await (await (await page().query_selector(name)).content_frame()).evaluate("innerWidth")
                    for name in ("#other", "#canvas")]
        return session._run(read)

    def said() -> list[str]:
        return session._run(lambda: page().evaluate("() => said.splice(0)"))

    async def by_ref(tab):
        outline, _controls = await session._outline(tab)
        ref = re.search(r'button "Pay" \[ref=(e\d+)\]', outline)[1]
        await (await session.locate(tab, ref)).click(timeout=5_000)
        return ""

    async def by_point(tab):
        await tab.page.mouse.click((800 + 100) * .15, 220 + (400 + 15) * .15)
        return ""

    assert widths() == [300, 1920], "with no pane"
    watch = None
    for scale in (1.0, 1.5, 2.0, 1.0):  # The page stays open while the pane's scale changes under it.
        pane = session.watch("chat", kind="pane", width=700, height=600, scale=scale)
        if watch:
            watch.close()
        watch = pane
        session._run(lambda: session._follow_live("chat"))
        assert widths() == [300, 1920], scale
        session.act("chat", "Click", by_ref)
        session.act("chat", "Click", by_point)
        assert said() == ["other BUTTON", "canvas H1"], scale
    watch.close()


def _inner_width(session, chat: str) -> int:
    return session._run(lambda: session._chats[chat].active.page.evaluate("innerWidth"))


def test_a_granted_local_page_opens_streams_is_captured_at_phone_size_and_recorded(browser, tmp_path):
    from PIL import Image
    import av

    session, origin = browser
    assert _open(session, "other", origin + "/").startswith("BLOCKED:")  # Not allowed anywhere yet.

    session.allow_local_address("chat", origin, source="you")
    opened = _open(session, "chat", origin + "/")
    assert "Local app" in opened
    # Another conversation's page still can't load it.
    assert _open(session, "other", origin + "/").startswith("BLOCKED:")

    # The pane's live picture: the page takes the pane's size (420×700 CSS pixels on a 2× screen),
    # so the site lays out for the pane and each JPEG is the pane's own pixels, shown 1:1.
    frames: list = []
    got = threading.Event()
    watch = session.watch("chat", kind="pane", width=420, height=700, scale=2.0,
                          on_frame=lambda frame: (frames.append(frame), len(frames) >= 3 and got.set()))
    assert got.wait(15)
    picture = Image.open(io.BytesIO(base64.b64decode(frames[-1].data)))
    assert picture.format == "JPEG" and (frames[-1].css_width, frames[-1].css_height) == (420, 700)
    assert picture.size == (840, 1400)
    assert _inner_width(session, "chat") == 420
    # With no pane showing, the page is a desktop window again.
    watch.close()
    session._run(lambda: session._follow_live("chat"))
    assert _inner_width(session, "chat") == 1280

    assert session.set_viewport("phone", "chat").startswith("The page now shows at phone size")
    image, words = session.capture_page("chat")
    assert image is not None and "phone size at 2× scale" in words
    picture = Image.open(io.BytesIO(image)).convert("RGB")
    assert picture.size == (390 * 2, 844 * 2)
    # The password field is covered.
    raw = picture.tobytes()
    cover = bytes((38, 40, 46))
    assert sum(raw[index:index + 3] == cover for index in range(0, len(raw), 3)) > 1000

    full, words = session.capture_page("chat", full_page=True)
    assert full is not None and "pixels of a longer page" in words
    width, height = Image.open(io.BytesIO(full)).size
    assert width >= 390 * 2 and height <= 16_384

    assert "Local app" in _open(session, "chat", origin + "/plain")
    ended = threading.Event()
    result: dict = {}

    def on_end(reason: str, video: Path | None) -> None:
        result.update(reason=reason, video=video)
        ended.set()

    recorder = session.start_recording(tmp_path / "rec.mp4", size_limit=20_000_000,
                                       on_end=on_end, thread_id="chat")
    deadline = time.monotonic() + 30
    while recorder.frames < 60 and time.monotonic() < deadline:
        ended.wait(0.1)
    session.stop_recording("chat", "agent")
    assert ended.wait(30)
    assert result["reason"] == "agent" and recorder.frames >= 12
    with av.open(str(result["video"])) as container:
        decoded = [frame for frame in container.decode(video=0)]
    assert len(decoded) >= 12
    # The phone size chosen above is kept: the video is the phone's shape, drawn twice over.
    assert {(frame.width, frame.height) for frame in decoded} == {(780, 1688)}
    # The page kept counting: the recording isn't one still picture.
    assert decoded[0].to_image().tobytes() != decoded[-1].to_image().tobytes()
