"""Gemini-powered product insights & price intelligence with evidence grounding."""
import hashlib
import json
import logging

from sqlalchemy.orm import Session

from .. import config
from ..db import AICache, Product, save_ai_cache
from . import llm, prices, reviews as reviews_svc, sources, specs as specs_svc

log = logging.getLogger("cartwise.ai_insights")

_SCHEMA = {
    "type": "object",
    "properties": {
        "worth_buying": {"type": "string"},
        "price_deal": {"type": "string"},
        "biggest_disadvantages": {"type": "array", "items": {"type": "string"}},
        "better_alternatives": {"type": "string"},
        "before_buying": {"type": "array", "items": {"type": "string"}},
        "price_wait_or_buy": {"type": "string"},
    },
    "required": [
        "worth_buying",
        "price_deal",
        "biggest_disadvantages",
        "better_alternatives",
        "before_buying",
        "price_wait_or_buy",
    ],
    "additionalProperties": False,
}


def _price_summary(offers: list[dict], history: list[dict]) -> dict:
    """Current lowest offer, plus the low/high across every real history series (provider history and
    CartWise's own observations). `history` is one entry per listing, each with its own `series`."""
    valid_offers = [o for o in offers if o.get("price") is not None]
    best = min(valid_offers, key=lambda o: o["price"]) if valid_offers else None
    lows, highs, points, sources_used = [], [], 0, set()
    for h in history:
        for s in h.get("series") or []:
            st = s.get("stats") or {}
            if (s.get("coverage") or {}).get("level") == "unavailable" or not st.get("observations"):
                continue
            lows.append(st["lowest"])
            highs.append(st["highest"])
            points += st["observations"]
            sources_used.add(s.get("source_label") or s.get("kind"))
    return {
        "current_lowest": best["price"] if best else None,
        "lowest_store": sources.store_name(best["store"]) if best else None,
        "historical_low": min(lows) if lows else None,
        "historical_high": max(highs) if highs else None,
        "history_points": points,
        "history_sources": sorted(x for x in sources_used if x),
    }


def _review_overview(rev: dict) -> dict:
    """Themes and genuine share across stores (the review analysis keeps themes per store)."""
    positive, complaints = [], []
    for s in rev.get("stores") or []:
        t = s.get("themes") or {}
        positive += [x for x in t.get("positive") or [] if x not in positive]
        complaints += [x for x in t.get("complaints") or [] if x not in complaints]
    total = rev.get("total") or 0
    genuine = (rev.get("counts") or {}).get("genuine", 0)
    return {"themes": {"positive": positive[:6], "complaints": complaints[:6]},
            "genuine_pct": round(100 * genuine / total) if total else None}


def _rule_fallback(product: Product, ps: dict, rev: dict) -> dict:
    cur = ps["current_lowest"]
    low = ps["historical_low"]
    if cur is not None and low is not None:
        if cur <= low * 1.05:
            deal = f"Current lowest price (₹{cur:,.0f} on {ps['lowest_store']}) is near the historical low of ₹{low:,.0f}."
            wait = "Good time to buy based on available price records."
        else:
            deal = f"Current lowest price is ₹{cur:,.0f} on {ps['lowest_store']}; historical low was ₹{low:,.0f}."
            wait = "Consider waiting or tracking if you want closer to the historical low."
    elif cur is not None:
        deal = f"Lowest observed price is ₹{cur:,.0f} on {ps['lowest_store']}. Not enough price history yet."
        wait = "Price history is limited; compare across stores before buying."
    else:
        deal = "Price data is currently unavailable."
        wait = "Check store pages directly for live pricing."

    complaints = _review_overview(rev)["themes"]["complaints"]
    disadvantages = complaints[:3] if complaints else ["Limited review and specification data available."]

    return {
        "ai_generated": False,
        "worth_buying": f"{product.title} has {rev.get('total', 0)} analysed review(s) and {len(product.listings)} store listing(s).",
        "price_deal": deal,
        "biggest_disadvantages": disadvantages,
        "better_alternatives": "Open the Compare or For You tabs to see how it ranks against other researched products.",
        "before_buying": [
            "Verify the exact variant and model number on the store page.",
            "Check seller rating and return/replacement policy.",
            "Confirm warranty coverage in India.",
        ],
        "price_wait_or_buy": wait,
        "price_summary": ps,
    }


def analyse_product_insights(db: Session, product: Product) -> dict:
    """Return Gemini-powered insights for a single product, cached in AICache."""
    offers = prices.offers(product)
    history = prices.history(product, db)
    ps = _price_summary(offers, history)
    rev = reviews_svc.analyse_product(product, sources.store_name, db=db)

    if not llm.enabled():
        return _rule_fallback(product, ps, rev)

    ev_hash = hashlib.sha256(
        json.dumps({"p": ps, "r": rev.get("total", 0), "l": len(product.listings)}, sort_keys=True).encode()
    ).hexdigest()[:16]
    cache_key = f"ai_insights:{product.id}:{ev_hash}"
    cached = db.get(AICache, cache_key)
    if cached and cached.value:
        return {**cached.value, "price_summary": ps, "ai_generated": True, "cached": True}

    specs = specs_svc.specs_with_sources(product, sources.store_name)
    evidence = {
        "title": product.title,
        "brand": product.brand,
        "category": product.category,
        "price_summary": ps,
        "offers": [
            {"store": sources.store_name(o["store"]), "price": o.get("price"), "seller": o.get("seller")}
            for o in offers[:6]
        ],
        "specs": [{"name": s["name"], "value": s["value"]} for s in specs[:12]],
        "reviews": {
            "total": rev.get("total", 0),
            **_review_overview(rev),
            "summary": (rev.get("summary") or {}).get("summary"),
        },
    }

    prompt = (
        "You are CartWise, an evidence-grounded shopping assistant in India. Answer these questions about "
        "the product using ONLY the evidence JSON below. Never invent prices, specs, or warranty terms. "
        "If data is missing, state that it is unavailable.\n"
        f"Evidence: {json.dumps(evidence, ensure_ascii=False)[:10000]}\n\n"
        "Answer concisely:\n"
        "- worth_buying: Is this product worth buying based on reviews and specs?\n"
        "- price_deal: Is the current price a good deal compared to offers and historical low/high?\n"
        "- biggest_disadvantages: Up to 3 real drawbacks or missing details.\n"
        "- better_alternatives: Whether the buyer should check alternatives in this category.\n"
        "- before_buying: 3 practical things to check before purchasing.\n"
        "- price_wait_or_buy: Whether to buy now or wait, strictly based on available price history."
    )

    out = llm._json_call(config.WRITER_MODEL, prompt, _SCHEMA, effort="medium", max_tokens=2000)
    if not out:
        return _rule_fallback(product, ps, rev)

    save_ai_cache(db, cache_key, "ai_insights", out)
    return {**out, "price_summary": ps, "ai_generated": True, "cached": False}
