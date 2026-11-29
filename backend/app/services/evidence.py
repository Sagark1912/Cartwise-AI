"""Structured evidence: every fact the recommendation uses, with where it came from.

Each record: id, kind, field, value, source, source_url, marketplace, collected_at,
status (verified | unverified | conflicting | unavailable) and quality (a short note).
Recommendation reasons and AI explanations may only state facts that reference these ids.
"""
from datetime import datetime

from .ingest import as_utc


class Evidence:
    def __init__(self):
        self.items: dict[str, dict] = {}

    def add(self, eid: str, kind: str, field: str, value, source: str, *, source_url: str | None = None,
            marketplace: str | None = None, collected_at=None, status: str = "verified", quality: str = "") -> str:
        if isinstance(collected_at, datetime):
            collected_at = as_utc(collected_at).isoformat(timespec="minutes")
        if eid not in self.items:
            self.items[eid] = {"id": eid, "kind": kind, "field": field, "value": value, "source": source,
                               "source_url": source_url, "marketplace": marketplace, "collected_at": collected_at,
                               "status": status, "quality": quality}
        return eid

    def get(self, eid: str) -> dict | None:
        return self.items.get(eid)

    def ids(self) -> set[str]:
        return set(self.items)

    def as_list(self, only: set[str] | None = None) -> list[dict]:
        return [v for k, v in self.items.items() if only is None or k in only]


def register_listing(ev: Evidence, l, store_label: str) -> dict[str, str]:
    """Price, shipping, seller, availability, warranty, returns for one listing."""
    seen = l.last_checked or l.updated_at
    page_status = "verified" if (l.origin or "page") in ("page", "demo") else "unverified"
    q = {"page": "read from the product page", "search": "read from a search results page (less detail)",
         "web": "from a web search result (may be out of date)", "demo": "demo store (fictional)"}.get(l.origin or "page", "")
    ids = {}
    if l.price is not None:
        ids["price"] = ev.add(f"price:{l.id}", "price", "listed price", l.price, store_label, source_url=l.url,
                              marketplace=l.store, collected_at=seen, status=page_status, quality=q)
    ids["shipping"] = ev.add(f"shipping:{l.id}", "price", "shipping charge",
                             l.delivery_fee, store_label, source_url=l.url, marketplace=l.store, collected_at=seen,
                             status="verified" if l.delivery_fee is not None else "unavailable",
                             quality="" if l.delivery_fee is not None else "not shown on the page")
    ids["seller"] = ev.add(f"seller:{l.id}", "seller", "seller",
                           (f"{l.seller} ({l.seller_rating}★)" if l.seller_rating else l.seller), store_label,
                           source_url=l.url, marketplace=l.store, collected_at=seen,
                           status="verified" if l.seller else "unavailable")
    ids["availability"] = ev.add(f"availability:{l.id}", "listing", "availability", l.availability or "unknown",
                                 store_label, source_url=l.url, marketplace=l.store, collected_at=seen,
                                 status="verified" if l.availability and l.availability != "unknown" else "unavailable")
    for f in ("warranty", "returns_policy", "delivery_text"):
        v = getattr(l, f)
        ids[f] = ev.add(f"{f}:{l.id}", "listing", f.replace("_", " "), v, store_label, source_url=l.url,
                        marketplace=l.store, collected_at=seen, status="verified" if v else "unavailable")
    return ids


def register_specs(ev: Evidence, p, store_label) -> list[str]:
    out = []
    for name, v in (p.specs or {}).items():
        if not isinstance(v, dict):
            continue
        conflicts = v.get("conflicts") or []
        src = v.get("source", "")
        base = src.split(" (")[0]
        out.append(ev.add(f"spec:{p.id}:{name[:40]}", "spec", name, v["value"], store_label(base) + src[len(base):],
                          marketplace=base, status="conflicting" if conflicts else "verified",
                          quality=("other stores state: " + "; ".join(f"{c['value']} ({store_label(c['source'])})" for c in conflicts))
                          if conflicts else "stated on the store page"))
    return out
