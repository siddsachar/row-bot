"""J3: a product's photos reach the person's client only through Row-Bot, for the chat that read the product.

The photo is fetched as the card shows it, through the safe fetcher: https to public addresses only, each
redirect checked, no cookies. It is served only as PNG, JPEG, WebP or GIF, judged by its bytes, never SVG or
whatever else a server labels as an image, and never larger than the cap.
"""

# ruff: noqa: F401, F811 -- imported pytest fixtures are requested by name.

from __future__ import annotations

import json

import pytest
from bs4 import BeautifulSoup

from tests.fixtures.public_web import PUBLIC_ADDRESS, public_web
from tests.subsystem.client_protocol.test_protocol_application import _client, service
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
PHOTOS = ["https://cdn.shop.example/teapot.png", "https://cdn.shop.example/teapot.svg",
          "https://cdn.shop.example/teapot-page.png", "https://cdn.shop.example/moved.png",
          "https://inside.example/teapot.png", "https://169.254.169.254/latest/meta-data/teapot.png"]


@pytest.fixture
def web(monkeypatch):
    with public_web(monkeypatch) as site:
        site.dns["cdn.shop.example"] = [PUBLIC_ADDRESS]
        site.dns["inside.example"] = ["10.0.0.5"]  # a public-looking name on a private address
        site.page(PHOTOS[0], PNG, "image/png")
        site.page(PHOTOS[1], b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', "image/png")
        site.page(PHOTOS[2], b"<!doctype html><p>Not a picture</p>", "image/png")
        site.redirect(PHOTOS[3], PHOTOS[4])
        yield site


def _read_product(chat: str) -> str:
    """A product page read in ``chat``; its id."""
    from row_bot import product_reader

    page = {"@type": "Product", "name": "Stoneware Teapot", "image": PHOTOS,
            "offers": {"@type": "Offer", "price": "34.50", "priceCurrency": "GBP"}}
    soup = BeautifulSoup(f'<script type="application/ld+json">{json.dumps(page)}</script>', "html.parser")
    return product_reader.read(soup, b"", "https://shop.example/teapot", chat).id


@pytest.fixture
def chats(service):
    from row_bot import threads

    return threads.create_thread("Teapots", seed_default_skills=False), threads.create_thread(
        "Something else", seed_default_skills=False)


def test_a_photo_of_a_product_read_in_this_chat_is_served_as_a_picture_and_kept_briefly(service, web, chats):
    chat, _ = chats
    product = _read_product(chat)

    with _client(service) as client:
        _, headers = bootstrap(client)
        url = f"/api/v1/conversations/{chat}/products/{product}/images/1"
        photo = client.get(url, headers=headers)
        again = client.get(url, headers=headers)

    assert photo.status_code == 200, photo.text
    assert photo.content == PNG and again.content == PNG
    assert photo.headers["content-type"] == "image/png"
    assert photo.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in photo.headers["content-security-policy"]
    assert web.served.count("cdn.shop.example/teapot.png") == 1  # the second came from the short-lived cache
    assert web.user_agents == ["Row-Bot"]


def test_another_chat_an_unknown_product_or_photo_and_no_session_get_nothing(service, web, chats):
    chat, other = chats
    product = _read_product(chat)

    with _client(service) as client:
        unauthenticated = client.get(f"/api/v1/conversations/{chat}/products/{product}/images/1")
        _, headers = bootstrap(client)
        refused = [client.get(path, headers=headers).status_code for path in (
            f"/api/v1/conversations/{other}/products/{product}/images/1",
            f"/api/v1/conversations/{chat}/products/prod-0000000000/images/1",
            f"/api/v1/conversations/{chat}/products/{product}/images/0",
            f"/api/v1/conversations/{chat}/products/{product}/images/9",
            f"/api/v1/conversations/{chat}/products/..%2Fprod/images/1")]

    assert unauthenticated.status_code == 401
    assert refused == [404, 404, 404, 404, 404]
    assert web.served == []  # nothing was fetched for any of them



def _picture(size: tuple[int, int], mode: str, kind: str) -> bytes:
    from io import BytesIO

    from PIL import Image

    output = BytesIO()
    Image.new(mode, size, (200, 120, 40, 128) if mode == "RGBA" else (200, 120, 40)).save(output, format=kind)
    return output.getvalue()


def test_a_photo_bigger_than_a_phone_needs_is_served_at_most_1600_px_across(web, chats):
    # R29: a shop's 5000 px originals reached the phone one at a time, if at all.
    from io import BytesIO

    from PIL import Image

    from row_bot import product_reader

    chat, _ = chats
    web.page(PHOTOS[0], _picture((4000, 3000), "RGB", "JPEG"), "image/jpeg")
    web.page(PHOTOS[3], _picture((2400, 2400), "RGBA", "PNG"), "image/png")
    product = _read_product(chat)

    photo, kind = product_reader.image(chat, product, 1)
    with Image.open(BytesIO(photo)) as shown:
        assert (kind, shown.format, shown.size) == ("image/jpeg", "JPEG", (1600, 1200))
    see_through, kind = product_reader.image(chat, product, 4)
    with Image.open(BytesIO(see_through)) as shown:
        assert (kind, shown.mode, shown.size) == ("image/png", "RGBA", (1600, 1600))


def test_a_photo_that_already_fits_is_served_as_it_came(web, chats):
    from row_bot import product_reader

    chat, _ = chats
    small = _picture((800, 600), "RGB", "JPEG")
    web.page(PHOTOS[0], small, "image/jpeg")

    assert product_reader.image(chat, _read_product(chat), 1) == (small, "image/jpeg")

def test_svg_html_and_oversized_files_are_never_served_as_photos(web, chats, monkeypatch):
    from row_bot import product_reader

    chat, _ = chats
    product = _read_product(chat)

    assert product_reader.image(chat, product, 2) is None  # SVG labelled image/png
    assert product_reader.image(chat, product, 3) is None  # HTML labelled image/png
    monkeypatch.setattr(product_reader, "IMAGE_MAX_BYTES", len(PNG) - 1)
    assert product_reader.image(chat, product, 1) is None


def test_a_photo_on_or_redirecting_to_a_private_address_is_refused_before_connecting(web, chats):
    from row_bot import product_reader

    chat, _ = chats
    product = _read_product(chat)

    assert product_reader.image(chat, product, 4) is None  # redirects to a name on a private address
    assert product_reader.image(chat, product, 5) is None  # a name on a private address
    assert product_reader.image(chat, product, 6) is None  # the cloud metadata address
    assert all(address == PUBLIC_ADDRESS for address, _ in web.connected)


def test_only_https_photos_are_kept_for_a_product(chats):
    from row_bot import product_reader

    chat, _ = chats
    page = {"@type": "Product", "name": "Teapot", "offers": {"price": "1"},
            "image": ["http://cdn.shop.example/plain.png", "file:///etc/passwd", "https://user:pw@cdn.shop.example/a.png",
                      "https://cdn.shop.example/ok.png"]}
    soup = BeautifulSoup(f'<script type="application/ld+json">{json.dumps(page)}</script>', "html.parser")

    found = product_reader.read(soup, b"", "https://shop.example/teapot", chat)

    assert found.images == ["https://cdn.shop.example/ok.png"]


def test_a_refused_photo_logs_the_rule_that_refused_it_never_the_link(web, chats, caplog):
    from row_bot import product_reader

    chat, _ = chats
    page = {"@type": "Product", "name": "Teapot", "offers": {"price": "1"},
            "image": ["https://cdn.shop.example/tall.png?width=5000&token=secret#zoom",
                      "https://cdn.shop.example:8443/side.png?token=secret", PHOTOS[3]]}
    soup = BeautifulSoup(f'<script type="application/ld+json">{json.dumps(page)}</script>', "html.parser")
    product = product_reader.read(soup, b"", "https://shop.example/teapot", chat).id

    with caplog.at_level("INFO", logger="row_bot.product_reader"):
        assert [product_reader.image(chat, product, number) for number in (1, 2, 3)] == [None, None, None]

    lines = [record.getMessage() for record in caplog.records if "photo" in record.getMessage()]
    assert lines == ["A product photo from cdn.shop.example couldn't be fetched: fragment",
                     "A product photo from cdn.shop.example couldn't be fetched: port",
                     "A product photo from cdn.shop.example couldn't be fetched: private_address"]
    assert "secret" not in caplog.text and "/side.png" not in caplog.text
