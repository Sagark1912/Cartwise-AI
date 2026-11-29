"""AI second opinion on listings the rules can't decide ("uncertain" matches).

The rules already reject anything with a conflicting identifier or attribute, so the AI only ever
sees close calls: titles that look alike, model numbers one character apart, pages that don't state
the colour. It answers two separate questions, using only the two listings' own text:
  same_model    is it the same product model (any colour/variant)?
  same_variant  is it also the same variant? "unknown" when either page doesn't say.
A "yes" on same_model groups the listing with that model (shown as "same model" on Compare);
only a "yes" on both joins it to the exact variant. Answers are cached.
"""
import hashlib
import json
import logging

from sqlalchemy.orm import Session

from .. import config
from ..db import AICache, Product
from . import llm

log = logging.getLogger("cartwise.ai_match")

_SCHEMA = {
    "type": "object",
    "properties": {
        "same_model": {"type": "boolean"},
        "same_variant": {"type": "string", "enum": ["yes", "no", "unknown"]},
        "reason": {"type": "string"},
    },
    "required": ["same_model", "same_variant", "reason"],
    "additionalProperties": False,
}


def _listing_facts(title: str, store: str, price, attrs: dict, model: str | None) -> dict:
    return {"store": store, "title": title, "price_inr": price, "model_number": model,
            "variant_details_stated": attrs or {}}


def judge(db: Session, new: dict, cand: Product) -> dict | None:
    """new: {title, store, price, attrs, model}. Returns {same_model, same_variant, reason} or None."""
    if not llm.enabled():
        return None
    first = cand.listings[0] if cand.listings else None
    other = _listing_facts(cand.title, first.store if first else "", first.price if first else None,
                           cand.attributes or {}, cand.model)
    mine = _listing_facts(new["title"], new["store"], new.get("price"), new.get("attrs") or {}, new.get("model"))
    payload = json.dumps({"a": mine, "b": other}, sort_keys=True, ensure_ascii=False)
    key = "ai_match:" + hashlib.sha256(payload.encode()).hexdigest()[:24]
    cached = db.get(AICache, key)
    if cached and cached.value:
        return cached.value
    prompt = (
        "You check whether two online store listings in India are the same product. Use ONLY the facts "
        "given; do not assume anything that isn't written.\n"
        f"Listing A: {json.dumps(mine, ensure_ascii=False)}\n"
        f"Listing B: {json.dumps(other, ensure_ascii=False)}\n\n"
        "same_model: true only if both are the same product model from the same brand (colour or storage may "
        "differ). Different generations or model numbers (e.g. XM5 vs XM6, 450 vs 550, Pro vs non-Pro) are "
        "NOT the same model. A store's colour/region suffix on the model number (e.g. WH1000XM5/B) is the same model.\n"
        "same_variant: 'yes' only if both listings clearly state the same variant details (colour, storage, RAM, "
        "size), or the product has no variants; 'no' if they state different ones; 'unknown' if either listing "
        "doesn't say.\n"
        "reason: one short sentence citing the words in the titles that decided it."
    )
    out = llm._json_call(config.WRITER_MODEL, prompt, _SCHEMA, effort="low", max_tokens=400)
    if not out or not isinstance(out.get("same_model"), bool):
        return None
    out = {"same_model": out["same_model"], "same_variant": out.get("same_variant", "unknown"),
           "reason": str(out.get("reason", ""))[:300], "provider": llm.provider()}
    db.merge(AICache(key=key, kind="ai_match", value=out))
    return out
