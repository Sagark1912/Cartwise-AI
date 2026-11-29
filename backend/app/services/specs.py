"""Specifications: what the store pages state, plus (with an AI key) specs read from the
page's own product text. Each spec keeps its source; nothing is filled in from memory."""
import hashlib

from sqlalchemy.orm import Session

from ..db import AICache, Product
from . import llm
from .ingest import merge_specs


def enrich_from_text(db: Session, product: Product, description: str | None, store: str) -> int:
    if not description or len(description) < 80 or not llm.enabled() or len(product.specs or {}) >= 8:
        return 0
    key = hashlib.sha256(f"specs|{product.title}|{description[:3500]}".encode()).hexdigest()
    cached = db.get(AICache, key)
    if cached:
        found = cached.value.get("specs", [])
    else:
        out = llm.extract_specs(product.title, description)
        found = (out or {}).get("specs") or []
        db.add(AICache(key=key, kind="specs", value={"specs": found}))
    before = len(product.specs or {})
    lowered = description.lower()
    # keep only values that really appear in the page text
    checked = {s["name"]: s["value"] for s in found
               if isinstance(s, dict) and s.get("name") and s.get("value") and str(s["value"]).lower()[:25] in lowered}
    merge_specs(product, checked, f"{store} (product text, read by AI)")
    return len(product.specs or {}) - before


def specs_with_sources(product: Product, store_name) -> list[dict]:
    out = []
    for k, v in (product.specs or {}).items():
        src = v.get("source", "") if isinstance(v, dict) else ""
        base = src.split(" (")[0]
        out.append({"name": k, "value": v["value"] if isinstance(v, dict) else v,
                    "source": store_name(base) + (src[len(base):] if src != base else "")})
    return out
