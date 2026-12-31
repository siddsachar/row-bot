"""A one-time card from Link goes into a shop's card fields in real Chromium (PAY5): the shop's own field and a
payment provider's frame on another origin, as Stripe's are. The model's snapshot never shows what went in.
Loopback only; skipped where no browser runtime is installed.
"""

from __future__ import annotations

import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.slow]

NUMBER = "4242424242424242"


def _serve(pages: dict[str, str]) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args) -> None:
            return None

        def do_GET(self) -> None:
            body = pages.get(self.path.split("?")[0], "<p>Not here</p>").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    from row_bot.agent import _current_thread_id_var
    from row_bot.browser import service
    from row_bot.browser.runtime import check_managed_browser_runtime, check_packaged_browser_runtime
    from row_bot.tools import browser_tool

    if service._installed_channel() is None and not (
        check_packaged_browser_runtime().ready or check_managed_browser_runtime().ready
    ):
        pytest.skip("No browser runtime is installed")
    monkeypatch.setattr(service, "PROFILE_DIR", tmp_path / "profile")
    provider = _serve({"/card": (
        "<!doctype html><title>Card</title><label>Card number <input autocomplete='cc-number'></label>"
        "<label>Expiry (MM / YY) <input autocomplete='cc-exp'></label>"
        "<label>CVC <input autocomplete='cc-csc'></label>")})
    frame_origin = f"http://127.0.0.1:{provider.server_address[1]}"
    shop = _serve({"/checkout": (
        "<!doctype html><title>Checkout</title><h1>Checkout</h1><p>Order total $35.99</p>"
        "<label>Name on card <input autocomplete='cc-name'></label>"
        f"<iframe title='Secure card payment' src='{frame_origin}/card' width=400 height=200></iframe>"
        "<button>Place order</button>")})
    shop_origin = f"http://127.0.0.1:{shop.server_address[1]}"
    manager = service.BrowserSessionManager()
    monkeypatch.setattr(browser_tool, "_session_manager", manager)
    token = _current_thread_id_var.set("card-fill")
    engine = manager.get_session()
    for origin in (shop_origin, frame_origin):
        engine.allow_local_address("card-fill", origin, source="you")
    try:
        yield engine, shop_origin
    finally:
        manager.kill_all()
        shop.shutdown()
        provider.shutdown()
        _current_thread_id_var.reset(token)


def test_a_one_time_card_goes_into_the_shop_and_its_payment_frame_and_the_snapshot_hides_it(checkout):
    from row_bot.tools import browser_tool

    engine, origin = checkout
    browser_tool.browser_navigate(url=f"{origin}/checkout")
    assert engine.asks_for_card("card-fill")
    card = {"number": NUMBER, "cvc": "314", "exp_month": "12", "exp_year": "2030", "name": "Sam Doe"}

    assert engine.fill_card("card-fill", card) is True
    assert card == {}  # Nothing of it stays with the caller.

    async def values():
        tab = engine._chat("card-fill").active
        found = []
        for frame in tab.page.frames:
            found += await frame.eval_on_selector_all("input", "inputs => inputs.map(input => input.value)")
        return found

    assert sorted(engine._run(values)) == sorted([NUMBER, "12 / 30", "314", "Sam Doe"])
    outline = browser_tool.browser_scroll(direction="down", amount=1)
    assert "textbox" in outline
    assert NUMBER not in outline and "4242 4242" not in outline
    assert not re.search(r"\b314\b", outline)  # As a number of its own: the page's port may contain it.
    assert NUMBER not in browser_tool.browser_extract()
