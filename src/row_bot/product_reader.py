"""Product facts from a page Row-Bot read (J3): name, price, availability, rating, retailer and photos.

``read_url`` hands each web page it reads here. A product page's own structured data says what it sells:
schema.org Product/Offer (JSON-LD), og: product tags, and on a Shopify store its public
``/products/<handle>.js``. Nothing is guessed from the page's text: a fact the page doesn't state is left
out, and a was-price only appears when the store marks one.

A product is kept with its chat only (the chat's own record, so its cards outlive a restart and go with it): the client
asks ``image`` for photo n of a product of that chat, and it is fetched then through the safe fetcher
(https, public addresses only, each redirect checked, no cookies) and kept briefly. Only PNG, JPEG, WebP and
GIF are served, by their bytes, never by what the server claims, and never SVG. A photo bigger than a card
or a phone's screen needs is drawn again at most ``PHOTO_PIXELS`` across (a shop's 5000 px originals reached a phone
one at a time, if at all); a GIF stays as it is, in case it moves.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import html as entities
import io
import json
import logging
import re
import threading
from typing import Any
from urllib.parse import urljoin, urlsplit

from row_bot.integrations import safe

logger = logging.getLogger(__name__)

PRODUCT_ID = re.compile(r"prod-[0-9a-f]{10}")
MAX_IMAGES = 8
MAX_KEPT = 64  # products kept per chat; the oldest go first
MAX_DROPPED = 256  # the ids of products a chat read and let go, so a card can say so (F2b)
IMAGE_MAX_BYTES = 5 * 1024 * 1024
PHOTO_PIXELS = 1600
_PHOTO_SOURCE_PIXELS = 64_000_000  # never decoded beyond this (a decompression bomb)
_JSON_LD_MAX = 1024 * 1024
_SHOPIFY_MAX = 512 * 1024
_SHOPIFY_PATH = re.compile(r"/products/([A-Za-z0-9][A-Za-z0-9._%-]{0,200})/?$")
_SHOPIFY_CURRENCY = re.compile(rb'Shopify\.currency\s*=\s*\{[^}]*"active"\s*:\s*"([A-Z]{3})"')
_AVAILABILITY = {
    "instock": "in stock", "instoreonly": "in store only", "limitedavailability": "limited stock",
    "onlineonly": "online only", "outofstock": "out of stock", "soldout": "sold out", "preorder": "pre-order",
    "presale": "pre-order", "backorder": "back order", "discontinued": "discontinued",
}
_WAS = ("strikethroughprice", "listprice", "msrp")

# Products by (chat, product id), a day; photos by (chat, product id, number), an hour.
_PRODUCTS = safe.TtlCache(24 * 3600, 256)
_IMAGES = safe.TtlCache(3600, 32)
# The same products by id alone, for a reply's words in a chat app; the id is a hash of its chat and page.
_BY_ID = safe.TtlCache(24 * 3600, 256)
_KEEPING = threading.Lock()


@dataclass
class Product:
    id: str = ""
    url: str = ""
    name: str = ""
    brand: str = ""
    price: str = ""
    currency: str = ""
    was_price: str = ""
    availability: str = ""
    rating: str = ""
    rating_count: int = 0
    retailer: str = ""
    checked: str = ""
    images: list[str] = field(default_factory=list)

    def block(self) -> str:
        """The product as read_url's result shows it to the model."""
        named = self.brand and self.brand.casefold() not in self.name.casefold()
        lines = [f"PRODUCT {self.id}", f"name: {self.name}" + (f" ({self.brand})" if named else "")]
        if self.price:
            lines.append(f"price: {self.price}" + (f" {self.currency}" if self.currency else "")
                         + (f", was {self.was_price}" if self.was_price else ""))
        if self.availability:
            lines.append(f"availability: {self.availability}")
        if self.rating:
            lines.append(f"rating: {self.rating}/5" + (f" from {self.rating_count:,} reviews" if self.rating_count else ""))
        lines += [f"retailer: {self.retailer}", f"checked: {self.checked}", f"images: {len(self.images)}"]
        return "\n".join(lines)


def read(soup: Any, html: bytes, source: str, chat: str) -> Product | None:
    """The product this page sells, kept for ``chat``; None when the page isn't a product page."""
    product = Product()
    for found in (_from_json_ld(soup, source), _from_meta(soup, source)):
        if found is not None:
            _fill(product, found)
    shopify = _from_shopify(html, source)
    if shopify is not None:  # The store's own data comes first; the page's tags fill its gaps (the currency).
        _fill(shopify, product)
        product = shopify
    if product.name and not product.images:
        # Its product data names no photo, but the page has one for sharing it (R29: a card without a picture).
        product.images = list(dict.fromkeys(_shared_images(_meta(soup), source)))
    if not product.name or not (product.price or product.images):
        return None
    product.url = source.split("#", 1)[0]
    product.id = "prod-" + hashlib.sha256(f"{chat}\n{product.url}".encode()).hexdigest()[:10]
    product.retailer = product.retailer or (urlsplit(source).hostname or "").removeprefix("www.")
    now = datetime.now().astimezone()
    product.checked = f"{now.day} {now:%b %H:%M}"  # The date too: a chat carried on tomorrow isn't today's price.
    product.images = product.images[:MAX_IMAGES]
    _PRODUCTS.put((chat, product.id), product)
    _BY_ID.put(product.id, product)
    _keep(chat, product)
    return product


def product(chat: str, product_id: str) -> Product | None:
    """A product read in this chat; None for any other id."""
    if not PRODUCT_ID.fullmatch(product_id or ""):
        return None
    found = _PRODUCTS.get((chat, product_id))
    if found is None:
        from row_bot import threads

        kept = threads.load_products(chat).get(product_id)
        if isinstance(kept, dict) and not kept.get("dropped"):
            names = {item.name for item in fields(Product)}
            found = Product(**{key: value for key, value in kept.items() if key in names})
            _PRODUCTS.put((chat, product_id), found)
    return found


def line(product_id: str) -> str:
    """A product a reply showed, in words for a chat app: a named link and its facts ('' when not kept)."""
    found = _BY_ID.get(product_id)
    if found is None:
        return ""
    price = " ".join(part for part in (found.price, found.currency) if part)
    facts = [f"{price}" + (f" (was {found.was_price})" if price and found.was_price else ""), found.availability,
             f"at {found.retailer}, checked {found.checked}"]
    return f"[{found.name}]({found.url}): " + ", ".join(fact for fact in facts if fact)


def was_read(chat: str, product_id: str) -> bool:
    """Whether this chat read the product, kept or let go since: an id it never read was made up (F2b)."""
    from row_bot import threads

    return product(chat, product_id) is not None or product_id in threads.load_products(chat)


def view(chat: str, product_id: str) -> dict[str, Any] | None:
    """What a product card shows: the facts, and how many photos there are (never their addresses)."""
    found = product(chat, product_id)
    if found is None:
        return None
    return {**asdict(found), "images": len(found.images)}


def forget(chat: str) -> None:
    """A deleted chat's products and photos leave memory too; its kept copy goes with the chat's row."""
    for _chat, product_id in _PRODUCTS.forget(lambda key: key[0] == chat):
        _BY_ID.forget(lambda key: key == product_id)
    _IMAGES.forget(lambda key: key[0] == chat)


def _keep(chat: str, found: Product) -> None:
    from row_bot import threads

    with _KEEPING:
        kept = threads.load_products(chat)
        kept.pop(found.id, None)
        kept[found.id] = asdict(found)
        # The oldest go first, each leaving its id behind: its card says it was let go, not that it never was.
        live = [key for key, value in kept.items() if not value.get("dropped")]
        for key in live[:max(0, len(live) - MAX_KEPT)]:
            kept[key] = {"dropped": True}
        dropped = [key for key, value in kept.items() if value.get("dropped")]
        for key in dropped[:max(0, len(dropped) - MAX_DROPPED)]:
            kept.pop(key)
        threads.save_products(chat, kept)


def image(chat: str, product_id: str, number: int) -> tuple[bytes, str] | None:
    """Photo ``number`` (from 1) of a product read in this chat, and its type; None when there is none to show."""
    found = product(chat, product_id)
    if found is None or not 1 <= number <= len(found.images):
        return None
    key = (chat, product_id, number)
    cached = _IMAGES.get(key)
    if cached is not None:
        return cached
    try:
        data = safe.fetch(found.images[number - 1], hosts=None, max_bytes=IMAGE_MAX_BYTES, timeout=10, redirects=3,
                          headers={"Accept": "image/webp,image/png,image/jpeg,image/gif"})
    except Exception as exc:  # Unreachable, refused or too large: the card shows its placeholder.
        logger.info("A product photo from %s couldn't be fetched: %s", urlsplit(found.images[number - 1]).hostname,
                    _failure(exc))
        return None
    kind = image_type(data)
    if kind is None:
        return None
    data, kind = _fitted(data, kind)
    _IMAGES.put(key, (data, kind))
    return data, kind


def _fitted(data: bytes, kind: str) -> tuple[bytes, str]:
    """The photo at most ``PHOTO_PIXELS`` across, drawn again upright without its metadata; as it was when it already
    fits, is a GIF, or doesn't decode (the browser then judges it as before)."""

    if kind == "image/gif":
        return data, kind
    from PIL import Image, ImageOps
    try:
        with Image.open(io.BytesIO(data)) as source:
            if max(source.size) <= PHOTO_PIXELS or source.width * source.height > _PHOTO_SOURCE_PIXELS:
                return data, kind
            source.draft("RGB", (PHOTO_PIXELS, PHOTO_PIXELS))  # A JPEG decodes at a fraction of its size.
            picture = ImageOps.exif_transpose(source)
            picture.thumbnail((PHOTO_PIXELS, PHOTO_PIXELS))
            output = io.BytesIO()
            if picture.mode in {"RGBA", "LA", "PA"} or "transparency" in picture.info:
                picture.save(output, format="PNG", optimize=True)
                return output.getvalue(), "image/png"
            picture.convert("RGB").save(output, format="JPEG", quality=85, optimize=True)
            return output.getvalue(), "image/jpeg"
    except (OSError, ValueError, Image.DecompressionBombError):
        return data, kind


def _failure(exc: Exception) -> str:
    """Why a photo wasn't fetched, for the log: the safe fetcher's rule, the shop's HTTP status or the error's
    type; never the link itself, whose query can carry anything."""
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return getattr(exc, "reason", None) or (f"HTTP {status}" if status else type(exc).__name__)


def image_type(data: bytes) -> str | None:
    """PNG, JPEG, WebP or GIF by the file's own first bytes; None for anything else (SVG, HTML, AVIF...)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def _fill(into: Product, other: Product) -> None:
    """Fill what ``into`` lacks from ``other``."""
    for name in ("name", "brand", "price", "currency", "was_price", "availability", "rating", "rating_count",
                 "retailer"):
        if not getattr(into, name):
            setattr(into, name, getattr(other, name))
    into.images = list(dict.fromkeys(into.images + other.images))


def _types(node: dict) -> set[str]:
    kind = node.get("@type")
    return {str(item).rsplit("/", 1)[-1] for item in (kind if isinstance(kind, list) else [kind]) if item}


def _first_product(roots: list[Any]) -> dict | None:
    """The first Product or ProductGroup, breadth first, so the page's own product comes before related ones."""
    queue = [(root, 0) for root in roots]
    while queue:
        node, depth = queue.pop(0)
        if isinstance(node, list):
            queue += [(item, depth) for item in node]
        elif isinstance(node, dict):
            if _types(node) & {"Product", "ProductGroup"}:
                return node
            if depth < 6:
                queue += [(value, depth + 1) for value in node.values() if isinstance(value, (dict, list))]
    return None


def _text(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("name") or ""
    if isinstance(value, list):
        value = value[0] if value else ""
    # Shops write their structured data HTML-escaped ("Men&#x27;s&#x20;Downpour"): decoded once, here, so neither
    # the card nor the model sees the entities.
    return " ".join(entities.unescape(str(value or "")).split())[:200]


def _amount(value: Any) -> str:
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return ""
    return f"{number:.2f}" if number.is_finite() and number >= 0 else ""


def _image_urls(value: Any, source: str) -> list[str]:
    items = value if isinstance(value, list) else [value]
    urls = []
    for item in items:
        if isinstance(item, dict):
            item = item.get("contentUrl") or item.get("url") or ""
        if isinstance(item, str) and item.strip():
            url = safe.public_url(urljoin(source, item.strip()))
            if url:
                urls.append(url)
    return urls


def _from_json_ld(soup: Any, source: str) -> Product | None:
    roots = []
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        text = script.string or script.get_text() or ""
        if len(text) > _JSON_LD_MAX:
            continue
        try:
            roots.append(json.loads(text, strict=False))
        except ValueError:
            continue
    node = _first_product(roots)
    if node is None:
        return None
    variants = node.get("hasVariant")
    variant = variants[0] if isinstance(variants, list) and variants and isinstance(variants[0], dict) else {}
    offers = node.get("offers") or variant.get("offers") or {}
    offer = next((item for item in (offers if isinstance(offers, list) else [offers]) if isinstance(item, dict)), {})
    found = Product(name=_text(node.get("name")), brand=_text(node.get("brand")),
                    price=_amount(offer.get("price", offer.get("lowPrice", ""))),
                    currency=_text(offer.get("priceCurrency")).upper()[:3],
                    retailer=_text(offer.get("seller")),
                    images=_image_urls(node.get("image") or variant.get("image"), source))
    specifications = offer.get("priceSpecification") or []
    for specification in specifications if isinstance(specifications, list) else [specifications]:
        if isinstance(specification, dict):
            kind = str(specification.get("priceType") or "").rsplit("/", 1)[-1].lower()
            if kind in _WAS:
                found.was_price = _amount(specification.get("price"))
            elif not found.price:
                found.price = _amount(specification.get("price"))
                found.currency = found.currency or _text(specification.get("priceCurrency")).upper()[:3]
    if found.was_price and found.price and Decimal(found.was_price) <= Decimal(found.price):
        found.was_price = ""
    availability = str(offer.get("availability") or "").rsplit("/", 1)[-1].lower()
    found.availability = _AVAILABILITY.get(availability, "")
    rating = node.get("aggregateRating")
    if isinstance(rating, dict):
        value = _amount(rating.get("ratingValue"))
        best = _amount(rating.get("bestRating")) or "5.00"
        if value and Decimal(best) > 0:
            found.rating = f"{Decimal(value) * 5 / Decimal(best):.1f}"
            count = str(rating.get("reviewCount") or rating.get("ratingCount") or "")
            found.rating_count = int(count) if count.isdigit() else 0
    return found


def _meta(soup: Any) -> dict[str, list[str]]:
    meta: dict[str, list[str]] = {}
    for tag in soup.find_all("meta"):
        key = str(tag.get("property") or tag.get("name") or "").strip().lower()
        if key and tag.get("content"):
            meta.setdefault(key, []).append(str(tag["content"]))
    return meta


def _shared_images(meta: dict[str, list[str]], source: str) -> list[str]:
    """The pictures a page names for sharing it (og:image, twitter:image)."""

    return _image_urls(meta.get("og:image:secure_url", []) + meta.get("og:image", []) + meta.get("twitter:image", [])
                       + meta.get("twitter:image:src", []), source)


def _from_meta(soup: Any, source: str) -> Product | None:
    meta = _meta(soup)

    def one(*keys: str) -> str:
        return next((meta[key][0] for key in keys if key in meta), "")

    price = _amount(one("product:price:amount", "og:price:amount"))
    if one("og:type").lower() not in {"product", "og:product", "product.item"} and not price:
        return None
    availability = one("product:availability", "og:availability").replace(" ", "").replace("_", "").lower()
    return Product(name=_text(one("og:title")), price=price,
                   currency=one("product:price:currency", "og:price:currency").upper()[:3],
                   availability=_AVAILABILITY.get(availability.rsplit("/", 1)[-1], ""),
                   retailer=_text(one("og:site_name")), brand=_text(one("product:brand")),
                   images=_shared_images(meta, source))


def _from_shopify(html: bytes, source: str) -> Product | None:
    """A Shopify store's own public product data, when the page is one of its product pages."""
    parts = urlsplit(source)
    handle = _SHOPIFY_PATH.search(parts.path)
    if handle is None or b"cdn.shopify.com" not in html or parts.scheme != "https":
        return None
    try:
        data = json.loads(safe.fetch(f"https://{parts.netloc}/products/{handle.group(1)}.js", hosts=None,
                                     max_bytes=_SHOPIFY_MAX, timeout=8, duration=10,
                                     headers={"Accept": "application/json"}))
    except Exception as exc:  # Not a store after all, or it refuses: the page's own tags stand.
        logger.info("A store's product data couldn't be read: %s", type(exc).__name__)
        return None
    if not isinstance(data, dict):
        return None

    def cents(value: Any) -> str:
        return _amount(Decimal(value) / 100) if isinstance(value, int) and value >= 0 else ""

    price = cents(data.get("price"))
    was = cents(data.get("compare_at_price"))
    currency = _SHOPIFY_CURRENCY.search(html)
    available = data.get("available")
    return Product(name=_text(data.get("title")), brand=_text(data.get("vendor")), price=price,
                   was_price=was if was and price and Decimal(was) > Decimal(price) else "",
                   currency=currency.group(1).decode() if currency else "",
                   availability="" if available is None else ("in stock" if available else "out of stock"),
                   images=_image_urls([image for image in data.get("images") or [] if isinstance(image, str)], source))
