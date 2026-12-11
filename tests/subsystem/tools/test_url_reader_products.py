"""J3: a product page read with read_url starts with its product's facts, taken from the page's own data.

schema.org Product/Offer (JSON-LD), og: product tags and a Shopify store's public product data give the name,
price, availability, rating, retailer and photos; nothing is guessed from the text, and a was-price appears
only when the store marks one. The shops here are small synthetic pages served from loopback.
"""
from __future__ import annotations

from datetime import datetime
import json
import re
from uuid import uuid4

import pytest

from tests.fixtures.public_web import PUBLIC_ADDRESS, public_web

pytestmark = pytest.mark.subsystem

TEAPOT = {
    "@context": "https://schema.org", "@type": "Product", "name": "Stoneware Teapot, 1.2 litres",
    "brand": {"@type": "Brand", "name": "Kiln & Co"},
    "image": ["/media/teapot-front.jpg", {"@type": "ImageObject", "url": "https://cdn.shop.example/teapot-side.jpg"},
              "http://insecure.example/teapot.jpg"],
    "aggregateRating": {"@type": "AggregateRating", "ratingValue": "4.6", "reviewCount": "212"},
    "offers": {"@type": "Offer", "price": "34.5", "priceCurrency": "gbp",
               "availability": "https://schema.org/InStock", "seller": {"@type": "Organization", "name": "Pottery Lane"}},
    "isRelatedTo": {"@type": "Product", "name": "Matching Mugs"},
}


def _page(*, json_ld: object = None, meta: str = "", body: str = "<p>Hand-thrown in small batches.</p>",
          extra: str = "") -> bytes:
    script = f'<script type="application/ld+json">{json.dumps(json_ld)}</script>' if json_ld is not None else ""
    return (f"<!doctype html><html><head><title>Shop</title>{meta}{script}{extra}</head>"
            f"<body><main><h1>Teapot</h1>{body}</main></body></html>").encode()


@pytest.fixture
def web(monkeypatch):
    with public_web(monkeypatch) as site:
        for name in ("shop.example", "cdn.shop.example", "store.example"):
            site.dns[name] = [PUBLIC_ADDRESS]
        yield site


@pytest.fixture
def chat():
    from row_bot.agent import _current_thread_id_var

    conversation = f"chat-{uuid4().hex}"
    token = _current_thread_id_var.set(conversation)
    yield conversation
    _current_thread_id_var.reset(token)


def _read(web, url: str, page: bytes, **paging) -> str:
    from row_bot.tools.url_reader_tool import _read_url

    web.page(url, page)
    return _read_url(url, **paging)


def _block(text: str) -> str:
    return text.split("\n\n")[1]


def test_a_product_page_starts_with_its_product_from_the_page_s_structured_data(web, chat, monkeypatch):
    from row_bot import product_reader

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 8, 9, 5)

    monkeypatch.setattr(product_reader, "datetime", Clock)
    text = _read(web, "https://shop.example/teapots/stoneware", _page(json_ld={"@graph": [
        {"@type": "WebPage", "name": "Shop"}, TEAPOT]}))

    block = _block(text)
    product_id = re.fullmatch(r"PRODUCT (prod-[0-9a-f]{10})", block.splitlines()[0]).group(1)
    assert block.splitlines()[1:] == [
        "name: Stoneware Teapot, 1.2 litres (Kiln & Co)",
        "price: 34.50 GBP",  # no was-price: the page marks none
        "availability: in stock",
        "rating: 4.6/5 from 212 reviews",
        "retailer: Pottery Lane",
        "checked: 8 Dec 09:05",  # with the date: a chat carried on tomorrow isn't today's price
        "images: 2",  # the http photo is left out
    ]
    assert "Hand-thrown in small batches." in text  # the page itself still follows
    kept = product_reader.product(chat, product_id)
    assert kept.images == ["https://shop.example/media/teapot-front.jpg", "https://cdn.shop.example/teapot-side.jpg"]
    assert product_reader.product("another-chat", product_id) is None  # kept for this chat only


def test_a_marked_strikethrough_price_is_the_was_price_and_a_rating_out_of_ten_is_scaled(web, chat):
    sale = {**TEAPOT, "aggregateRating": {"ratingValue": 9, "bestRating": 10},
            "offers": {**TEAPOT["offers"], "priceSpecification": [
                {"@type": "UnitPriceSpecification", "priceType": "https://schema.org/StrikethroughPrice",
                 "price": 45, "priceCurrency": "GBP"}]}}

    block = _block(_read(web, "https://shop.example/teapots/sale", _page(json_ld=sale)))

    assert "price: 34.50 GBP, was 45.00" in block
    assert "rating: 4.5/5\n" in block  # no review count given, none shown


def test_a_brand_already_in_the_name_is_not_repeated(web, chat):
    named = {**TEAPOT, "name": "KILN & CO Stoneware Teapot"}

    block = _block(_read(web, "https://shop.example/teapots/named", _page(json_ld=named)))

    assert block.splitlines()[1] == "name: KILN & CO Stoneware Teapot"


def test_a_shop_s_html_escaped_names_are_read_as_text_by_the_model_and_the_card(web, chat):
    from row_bot import product_reader

    escaped = {**TEAPOT, "name": "Men&#x27;s&#x20;Downpour&#x20;Waterproof&#x20;Jacket", "brand": "Rab &amp; Co",
               "offers": {**TEAPOT["offers"], "seller": {"name": "Outdoor&nbsp;Shop"}}}

    block = _block(_read(web, "https://shop.example/jackets/downpour", _page(json_ld=escaped)))

    assert block.splitlines()[1] == "name: Men's Downpour Waterproof Jacket (Rab & Co)"
    assert "retailer: Outdoor Shop" in block
    product_id = block.splitlines()[0].removeprefix("PRODUCT ")
    card = product_reader.view(chat, product_id)
    assert (card["name"], card["brand"]) == ("Men's Downpour Waterproof Jacket", "Rab & Co")


def test_og_product_tags_stand_in_when_the_page_has_no_structured_data(web, chat):
    meta = ('<meta property="og:type" content="product"><meta property="og:title" content="Linen Tea Towel">'
            '<meta property="og:site_name" content="Kitchen Corner">'
            '<meta property="og:image" content="https://cdn.shop.example/towel.jpg">'
            '<meta property="product:price:amount" content="12"><meta property="product:price:currency" content="EUR">'
            '<meta property="product:availability" content="out of stock">')

    block = _block(_read(web, "https://shop.example/towel", _page(meta=meta)))

    assert block.splitlines()[1:4] == ["name: Linen Tea Towel", "price: 12.00 EUR", "availability: out of stock"]
    assert "retailer: Kitchen Corner" in block and block.endswith("images: 1")



def test_a_product_whose_data_names_no_photo_takes_the_picture_the_page_shares(web, chat):
    # R29: a shop's JSON-LD without an image, on a page whose og:type isn't "product", gave a card with no picture.
    plain = {key: value for key, value in TEAPOT.items() if key != "image"}
    meta = ('<meta property="og:type" content="website">'
            '<meta name="twitter:image" content="https://cdn.shop.example/teapot-share.jpg">')

    block = _block(_read(web, "https://shop.example/teapot", _page(json_ld=plain, meta=meta)))

    assert block.splitlines()[1] == "name: Stoneware Teapot, 1.2 litres (Kiln & Co)"
    assert block.endswith("images: 1")

def test_a_shopify_store_s_own_product_data_gives_its_compare_at_price_and_photos(web, chat):
    web.page("https://store.example/products/stoneware-teapot.js", json.dumps({
        "title": "Stoneware Teapot", "vendor": "Kiln & Co", "price": 3450, "compare_at_price": 4500,
        "available": False, "images": ["//cdn.shop.example/files/teapot-1.jpg", "//cdn.shop.example/files/teapot-2.jpg"],
    }).encode(), "application/json")
    shop = _page(meta='<meta property="og:type" content="product"><meta property="og:title" content="Teapot">',
                 extra='<script src="https://cdn.shopify.com/s/files/theme.js"></script>'
                       '<script>Shopify.currency = {"active":"GBP","rate":"1.0"};</script>')

    block = _block(_read(web, "https://store.example/collections/kitchen/products/stoneware-teapot", shop))

    assert block.splitlines()[1:4] == ["name: Stoneware Teapot (Kiln & Co)", "price: 34.50 GBP, was 45.00",
                                       "availability: out of stock"]
    assert "retailer: store.example" in block and block.endswith("images: 2")


def test_pages_that_sell_nothing_read_as_before(web, chat):
    article = {"@type": "Article", "headline": "Brewing tea", "image": "https://cdn.shop.example/tea.jpg"}
    for page in (_page(), _page(json_ld=article), _page(extra='<script type="application/ld+json">{not json</script>')):
        text = _read(web, "https://shop.example/blog/brewing", page)

        assert text.startswith("SOURCE_URL: https://shop.example/blog/brewing\n\nTitle: Shop\n\n")
        assert "PRODUCT" not in text


def test_only_the_first_window_of_a_long_product_page_carries_the_product(web, chat):
    long = _page(json_ld=TEAPOT, body="<p>" + "Glazed by hand. " * 400 + "</p>")

    first = _read(web, "https://shop.example/teapots/long", long, limit=1_000)
    later = _read(web, "https://shop.example/teapots/long", long, offset=1_000, limit=1_000)

    assert "PRODUCT prod-" in first and "PRODUCT" not in later
