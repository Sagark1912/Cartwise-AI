"""Gemini-powered product comparison analysis with evidence grounding and rule-based fallback."""
import hashlib
import json
import logging

from sqlalchemy.orm import Session

from .. import config
from ..db import AICache, Product, save_ai_cache
from . import llm

log = logging.getLogger("cartwise.ai_compare")

_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "differences": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "aspect": {"type": "string"},
                    "detail": {"type": "string"},
                    "winner_product_id": {"type": ["integer", "null"]},
                },
                "required": ["aspect", "detail", "winner_product_id"],
                "additionalProperties": False,
            },
        },
        "per_product": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "product_id": {"type": "integer"},
                    "title": {"type": "string"},
                    "pros": {"type": "array", "items": {"type": "string"}},
                    "cons": {"type": "array", "items": {"type": "string"}},
                    "best_for": {"type": "string"},
                },
                "required": ["product_id", "title", "pros", "cons", "best_for"],
                "additionalProperties": False,
            },
        },
        "value_assessment": {"type": "string"},
        "verdict": {"type": "string"},
        "missing_information": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "differences", "per_product", "value_assessment", "verdict", "missing_information"],
    "additionalProperties": False,
}


def _evidence_hash(rows: list[dict], budget: float | None) -> str:
    payload = json.dumps({"rows": [(r.get("product_id"), r.get("best_price"), r.get("score")) for r in rows],
                          "budget": budget}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _rule_fallback(rows: list[dict], category: str, budget: float | None) -> dict:
    if not rows:
        return {
            "ai_generated": False,
            "summary": "No products available to compare yet.",
            "differences": [],
            "per_product": [],
            "value_assessment": "Not enough products researched in this category.",
            "verdict": "Open more products in this category to compare them.",
            "missing_information": [],
        }
    ranked = sorted(rows, key=lambda r: -(r.get("score") or 0))
    best = ranked[0]
    priced = [r for r in rows if r.get("best_price") is not None]
    cheapest = min(priced, key=lambda r: r["best_price"]) if priced else None

    per_product = []
    for r in rows:
        per_product.append({
            "product_id": r["product_id"],
            "title": r["title"],
            "pros": r.get("strengths") or ["Researched in " + category],
            "cons": r.get("weaknesses") or (r.get("requirement_issues") or ["Limited spec data"]),
            "best_for": "Best overall score" if r["product_id"] == best["product_id"] else (
                "Lowest price" if cheapest and r["product_id"] == cheapest["product_id"] else "Alternative option"
            ),
        })

    diffs = []
    if len(priced) >= 2:
        high = max(priced, key=lambda r: r["best_price"])
        if high["product_id"] != cheapest["product_id"]:
            diffs.append({
                "aspect": "Price",
                "detail": f"{cheapest['title']} is ₹{cheapest['best_price']:,.0f} vs {high['title']} at ₹{high['best_price']:,.0f}.",
                "winner_product_id": cheapest["product_id"],
            })

    val_msg = (f"{cheapest['title']} offers the lowest price at ₹{cheapest['best_price']:,.0f}."
               if cheapest else "Price data is currently unavailable for comparison.")
    verdict_msg = f"{best['title']} ranks highest overall based on available evidence."
    if budget and best.get("best_price") and best["best_price"] > budget:
        verdict_msg += f" Note: its price (₹{best['best_price']:,.0f}) exceeds your ₹{budget:,.0f} budget."

    return {
        "ai_generated": False,
        "summary": f"Compared {len(rows)} {category} product(s) using collected specs, prices, and reviews.",
        "differences": diffs,
        "per_product": per_product,
        "value_assessment": val_msg,
        "verdict": verdict_msg,
        "missing_information": [],
    }


def analyse_comparison(db: Session, product: Product, rows: list[dict], budget: float | None = None) -> dict:
    """Return Gemini-powered comparison analysis, cached in AICache, with rule-based fallback."""
    if len(rows) < 2 or not llm.enabled():
        return _rule_fallback(rows, product.category, budget)

    ev_hash = _evidence_hash(rows, budget)
    cache_key = f"ai_compare:{product.id}:{ev_hash}"
    cached = db.get(AICache, cache_key)
    if cached and cached.value:
        return {**cached.value, "ai_generated": True, "cached": True}

    slim_products = []
    for r in rows[:6]:
        slim_products.append({
            "product_id": r.get("product_id"),
            "title": r.get("title"),
            "brand": r.get("brand"),
            "best_price_inr": r.get("best_price"),
            "best_store": r.get("best_store"),
            "score": r.get("score"),
            "strengths": r.get("strengths", []),
            "weaknesses": r.get("weaknesses", []),
            "criteria": [
                {"label": c["label"], "score": c["score"], "detail": c.get("detail")}
                for c in (r.get("criteria") or []) if c.get("score") is not None
            ][:8],
            "requirement_issues": r.get("requirement_issues", []),
        })

    prompt = (
        "You are CartWise, an expert shopping analyst in India. Compare these products using ONLY the "
        "collected evidence below. Never invent specifications, prices, ratings, or warranty terms.\n"
        "If information is missing, list it in missing_information.\n"
        f"Category: {product.category}\n"
        f"Buyer budget (INR): {budget if budget else 'Not specified'}\n"
        f"Products: {json.dumps(slim_products, ensure_ascii=False)[:12000]}\n\n"
        "Provide:\n"
        "1. summary: 2-sentence overview of how these products compare.\n"
        "2. differences: key differences (Price, Specs, Reviews, Value) with winner_product_id.\n"
        "3. per_product: pros, cons, and best_for for each product.\n"
        "4. value_assessment: which offers the best value for money and why (cite ₹ prices).\n"
        "5. verdict: clear final recommendation based on evidence.\n"
        "6. missing_information: any important specs/details that were unavailable."
    )

    out = llm._json_call(config.WRITER_MODEL, prompt, _SCHEMA, effort="medium", max_tokens=3000)
    if not out:
        return _rule_fallback(rows, product.category, budget)

    save_ai_cache(db, cache_key, "ai_compare", out)
    return {**out, "ai_generated": True, "cached": False}
