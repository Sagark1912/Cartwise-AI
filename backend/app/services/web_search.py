"""Finding the same product on other online stores with a live web search.

Uses Gemini with Google Search grounding. This needs a Gemini key with billing turned on:
the free tier answers search requests with "quota exceeded". Every price found this way is
shown as "found by web search, check on the store", because search results can be out of date.
"""
import json
import logging
import re
import time

from .. import config
from ..schemas import ProductIn
from . import llm
from .sources import store_id_from_url

log = logging.getLogger("cartwise.search")

CACHE_SECONDS = 6 * 3600
PAUSE_AFTER_QUOTA = 30 * 60
_cache: dict[int, tuple[float, list[ProductIn]]] = {}
_paused_until = 0.0

STATUS_TEXT = {
    "not_configured": "Automatic search of other stores needs a Gemini key with billing turned on.",
    "unavailable": "Automatic store search isn't available on this Gemini plan (free tier). "
                   "Turn on billing in Google AI Studio to enable it.",
    "error": "The web search didn't answer this time. Try again in a minute.",
}


def enabled() -> bool:
    return config.LLM_PROVIDER == "gemini" and llm._gemini is not None


def parse_results(text: str, product_title: str, exclude_url: str) -> list[ProductIn]:
    """Turn the model's JSON answer into listings, dropping anything incomplete."""
    m = re.search(r"\[.*\]", text or "", re.S)
    if not m:
        return []
    try:
        items = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    out, seen = [], set()
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        url, title = str(it.get("url") or ""), str(it.get("title") or product_title)
        try:
            price = float(str(it.get("price")).replace(",", "").replace("₹", "").strip())
        except (TypeError, ValueError):
            continue
        if not url.startswith(("http://", "https://")) or price <= 0 or url == exclude_url:
            continue
        store = store_id_from_url(url)
        if store in seen or "google." in store or "vertexaisearch" in store:
            continue
        seen.add(store)
        out.append(ProductIn(store=store, url=url, title=title[:300], price=price, currency="INR"))
    return out


def find_offers(product_id: int, title: str, brand: str | None, model: str | None,
                exclude_url: str) -> tuple[str, list[ProductIn]]:
    """Returns (status, offers). Status: found | none | not_configured | unavailable | error."""
    global _paused_until
    if not enabled():
        return "not_configured", []
    hit = _cache.get(product_id)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return ("found" if hit[1] else "none"), hit[1]
    if time.time() < _paused_until:
        return "unavailable", []

    from google.genai import errors, types
    from .sources import search_name
    short = search_name(title)
    name = " ".join(x for x in (brand, model) if x and x.lower() not in short.lower()) + " " + short
    prompt = (
        f"Search the web for the current price in India of this exact product: \"{name.strip()}\".\n"
        "Look at Indian online stores such as Amazon.in, Flipkart, Croma, Reliance Digital, Vijay Sales, "
        "Tata CLiQ, JioMart and the brand's own website.\n"
        "Return ONLY a JSON array. Each item: {\"store\": store name, \"title\": the product title on that store, "
        "\"price\": price in INR as a number, \"url\": the product page URL on that store}.\n"
        "Include only listings of the same model and variant. Leave out stores where you did not find a price. "
        "Do not guess prices."
    )
    try:
        resp = llm._gemini.models.generate_content(
            model=config.GEMINI_MODEL, contents=prompt,
            config=types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())]))
        offers = parse_results(resp.text or "", title, exclude_url)
    except errors.APIError as e:
        if e.code == 429:
            _paused_until = time.time() + PAUSE_AFTER_QUOTA
            log.warning("Web search quota exceeded; pausing search for 30 minutes")
            return "unavailable", []
        log.warning("Web search error %s: %s", e.code, (e.message or "")[:200])
        return "error", []
    except Exception as e:
        log.warning("Web search failed: %s", type(e).__name__)
        return "error", []
    _cache[product_id] = (time.time(), offers)
    return ("found" if offers else "none"), offers
