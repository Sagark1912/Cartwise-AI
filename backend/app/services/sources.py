"""Where offers from *other* stores come from.

The extension always sends the page the user is looking at. To show the same product on
other stores, the backend needs a source of offers. Plug real sources in here, for example:
  * Amazon Product Advertising API / Flipkart Affiliate API (approved accounts needed)
  * a shopping-search API
Check each store's terms before adding a source.

The only built-in source is the demo catalog, used for the fictional demo stores.
Listings from real stores are compared with whatever other-store listings the user
(or a source) has already sent to the backend.
"""
import json
from functools import lru_cache
from urllib.parse import quote_plus, urlparse

from .. import config
from ..schemas import ProductIn

# Store ids are the website's domain without "www.", so any shop works.
STORE_NAMES = {
    "amazon.in": "Amazon.in", "flipkart.com": "Flipkart", "croma.com": "Croma",
    "reliancedigital.in": "Reliance Digital", "vijaysales.com": "Vijay Sales", "tatacliq.com": "Tata CLiQ",
    "myntra.com": "Myntra", "ajio.com": "AJIO", "nykaa.com": "Nykaa", "meesho.com": "Meesho",
    "jiomart.com": "JioMart", "snapdeal.com": "Snapdeal", "boat-lifestyle.com": "boAt", "apple.com": "Apple",
    "samsung.com": "Samsung", "decathlon.in": "Decathlon", "firstcry.com": "FirstCry", "pepperfry.com": "Pepperfry",
}
# Stores offered as one-click searches in the side panel.
# The four supported research stores, with their own search pages (opened by the user).
SEARCH_STORES = [
    ("amazon.in", "https://www.amazon.in/s?k={q}"),
    ("flipkart.com", "https://www.flipkart.com/search?q={q}"),
    ("croma.com", "https://www.croma.com/searchB?q={q}%3Arelevance&text={q}"),
    ("reliancedigital.in", "https://www.reliancedigital.in/products?q={q}"),
]
RESEARCH_STORES = [s for s, _ in SEARCH_STORES]


def store_id_from_url(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    for prefix in ("m.", "dl."):
        if host.startswith(prefix) and host.count(".") >= 2:
            host = host[len(prefix):]
    return host or "unknown"


def store_name(store: str) -> str:
    demo = _demo_catalog().get("stores", {}).get(store)
    if demo:
        return f'{demo["name"]} (demo)'
    if store in STORE_NAMES:
        return STORE_NAMES[store]
    first = store.split(".")[0]
    return first[:1].upper() + first[1:] if first else store


def search_name(title: str) -> str:
    """Short, general product name for store searches (drops marketing fluff and keeps up to 6 core words)."""
    import re
    cleaned = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", title or "")
    name = re.split(r"\s*[|–—]\s*|\s+-\s+|,|\b(?:with|for|compatible|featuring|ideal)\b", cleaned, maxsplit=1, flags=re.I)[0].strip()
    name = re.sub(r"\s+", " ", name) or (title or "").strip()
    return " ".join(name.split()[:6])


def search_links(title: str, exclude: set[str]) -> list[dict]:
    """Search pages on other stores. When the user opens a product from one of these,
    the extension reads it and it joins the comparison. No scraping by the server."""
    name = search_name(title)
    q = quote_plus(name)
    links = []
    for store, pattern in SEARCH_STORES:
        if store in exclude:
            continue
        url = pattern.format(q=q) if pattern else \
            f"https://www.google.com/search?q={quote_plus(name + ' site:' + store)}"
        links.append({"store": store, "store_name": STORE_NAMES[store], "url": url})
    return links


def is_demo_product(p) -> bool:
    return any(is_demo_store(l.store) for l in p.listings)


def same_world(a, b) -> bool:
    """Fictional demo products are only ever compared with each other, never with real ones."""
    return is_demo_product(a) == is_demo_product(b)


def is_demo_store(store: str) -> bool:
    return store.endswith("-demo")


@lru_cache(maxsize=1)
def _demo_catalog() -> dict:
    if not config.DEMO_CATALOG.exists():
        return {"listings": []}
    return json.loads(config.DEMO_CATALOG.read_text(encoding="utf-8"))


def demo_listings() -> list[dict]:
    return _demo_catalog()["listings"]


def to_product_in(item: dict) -> ProductIn:
    fields = ProductIn.model_fields.keys()
    return ProductIn(**{k: v for k, v in item.items() if k in fields})


def demo_history(url: str) -> list[tuple[str, float]]:
    for item in demo_listings():
        if item["url"] == url:
            return [(d, p) for d, p in item["history"]]
    return []


def discover(p: ProductIn) -> list[ProductIn]:
    """Other-store offers and similar products for the page being viewed."""
    if is_demo_store(p.store):
        return [to_product_in(i) for i in demo_listings() if i["url"] != p.url]
    return []


def current_price(store: str, url: str) -> float | None:
    """Used by the scheduled snapshot job. Real stores need an approved API here."""
    if is_demo_store(store):
        for item in demo_listings():
            if item["url"] == url:
                return float(item["price"])
    return None
