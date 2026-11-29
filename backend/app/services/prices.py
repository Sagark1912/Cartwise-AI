"""Price comparison and price history, built only from timestamped observations.

Every price record says when it was seen and how (the user's product page, a search results
page, a web search, a scheduled check, or demo sample data). With fewer than two observations
the history is reported as unavailable rather than filled in.
"""
from datetime import timedelta

from ..config import HISTORY_DAYS
from ..db import Listing, Product
from .ingest import as_utc

SOURCE_LABELS = {
    "page": "Seen by CartWise on the product page",
    "search": "Seen on the store's search results page",
    "web": "Web search result (may be out of date)",
    "job": "Scheduled price check",
    "demo": "Demo sample data (not real)",
}
AVAILABILITY_LABELS = {"in_stock": "In stock", "out_of_stock": "Out of stock", "preorder": "Pre-order",
                       "unknown": "Availability not shown"}


def total_cost(listing: Listing) -> float | None:
    """Comparison basis: listed price plus shipping when the page stated shipping.
    (Unknown shipping is NOT assumed free; offer_dict flags it.)"""
    if listing.price is None:
        return None
    return round(listing.price + (listing.delivery_fee or 0), 2)


def final_price(listing: Listing) -> float | None:
    """Only when every component is known: listed price + stated shipping. Coupons, bank and
    membership offers are conditional, so they are shown but never subtracted."""
    if listing.price is None or listing.delivery_fee is None:
        return None
    return round(listing.price + listing.delivery_fee, 2)


def discount_pct(listing: Listing) -> float | None:
    if listing.price and listing.list_price and listing.list_price > listing.price:
        return round(100 * (listing.list_price - listing.price) / listing.list_price, 1)
    return None


def offer_dict(listing: Listing) -> dict:
    return {
        "listing_id": listing.id, "store": listing.store, "url": listing.url, "title": listing.title,
        "price": listing.price, "list_price": listing.list_price, "discount_pct": discount_pct(listing),
        "delivery_fee": listing.delivery_fee, "shipping_known": listing.delivery_fee is not None,
        "delivery_days": listing.delivery_days, "delivery_text": listing.delivery_text,
        "total": total_cost(listing), "final_price": final_price(listing),
        "offers": listing.offers or [], "warranty": listing.warranty, "returns_policy": listing.returns_policy,
        "match_confidence": listing.match_confidence, "retailer_product_id": listing.retailer_product_id,
        "currency": listing.currency, "seller": listing.seller,
        "seller_rating": listing.seller_rating, "rating": listing.rating, "rating_count": listing.rating_count,
        "origin": listing.origin or "page",
        "availability": listing.availability or "unknown",
        "availability_label": AVAILABILITY_LABELS.get(listing.availability or "unknown", "Availability not shown"),
        "last_seen": as_utc(listing.updated_at).isoformat() if listing.updated_at else None,
        "last_checked": as_utc(listing.last_checked).isoformat() if listing.last_checked else None,
        "price_source": SOURCE_LABELS.get(listing.snapshots[-1].source if listing.snapshots else "page", "page"),
    }


def offers(product: Product) -> list[dict]:
    items = [offer_dict(l) for l in product.listings]
    buyable = [o["total"] for o in items if o["total"] is not None and o["availability"] != "out_of_stock"]
    lowest = min(buyable) if buyable else None
    for o in items:
        o["is_lowest"] = lowest is not None and o["total"] == lowest and o["availability"] != "out_of_stock"
    return sorted(items, key=lambda o: (o["total"] is None, o["availability"] == "out_of_stock", o["total"] or 0))


def deal_verdict(prices: list[float], current: float | None, days: int, observations: int, first: str | None,
                 average: float | None = None) -> str:
    if current is None:
        return "No current price available."
    if observations < 2:
        when = f" ({first})" if first else ""
        return f"Historical data unavailable: CartWise has only one price observation so far{when}."
    if len(prices) < 3:
        return f"Only {observations} price observations over {days} day(s): too few to judge the trend."
    low = min(prices)
    avg = average if average else sum(prices) / len(prices)   # time-weighted when the provider gives change points
    if current <= low * 1.01:
        return f"Lowest price seen in the last {days} days."
    if current < avg:
        return f"Below the {days}-day average of ₹{avg:,.0f}."
    return f"Above the {days}-day average of ₹{avg:,.0f}; the lowest seen was ₹{low:,.0f}. Waiting may pay off."


def listing_history(l: Listing) -> dict:
    snaps = sorted(l.snapshots, key=lambda s: as_utc(s.captured_at))
    if snaps:
        end = as_utc(snaps[-1].captured_at)
        snaps = [s for s in snaps if as_utc(s.captured_at) >= end - timedelta(days=HISTORY_DAYS)]
    daily: dict[str, float] = {}
    for s in snaps:  # one chart point per day (last price seen that day)
        daily[as_utc(s.captured_at).date().isoformat()] = s.price
    points = [{"date": d, "price": p} for d, p in sorted(daily.items())]
    prices = [p["price"] for p in points]
    span = (as_utc(snaps[-1].captured_at).date() - as_utc(snaps[0].captured_at).date()).days if snaps else 0
    avg = sum(prices) / len(prices) if prices else None
    first = points[0]["date"] if points else None
    return {
        "listing_id": l.id, "store": l.store, "points": points,
        "records": [{"time": as_utc(s.captured_at).isoformat(timespec="minutes"), "price": s.price,
                     "source": s.source, "source_label": SOURCE_LABELS.get(s.source, s.source)} for s in snaps][-200:],
        "observations": len(snaps), "days_covered": span,
        "source": "demo" if any(s.source == "demo" for s in snaps) else "recorded",
        "since": first, "min": min(prices) if prices else None, "max": max(prices) if prices else None,
        "average": round(avg, 2) if avg else None,
        "fluctuation_pct": round(100 * (max(prices) - min(prices)) / avg, 1) if avg and len(prices) > 1 else None,
        "current": l.price, "list_price": l.list_price, "discount_pct": discount_pct(l),
        "verdict": deal_verdict(prices, l.price, max(span, 1), len(snaps), first),
    }


PROVIDER_LABELS = {"aipricehistory": "AIPriceHistory (Amazon price tracker)"}


def coverage(points: list[tuple[str, float]], window_days: int, kind: str, earliest_known: str | None = None) -> dict:
    """How much of the last `window_days` real data covers. Missing days are never filled in."""
    from datetime import date
    today = date.today()
    start = today - timedelta(days=window_days)
    if kind == "own":
        if not points:
            return {"level": "unavailable", "text": "No CartWise price history yet. We'll build your price history as we collect more price observations."}
        if len(points) < 2:
            return {"level": "unavailable", "text": f"1 day recorded ({points[0][0]}). History will build as more observations are collected."}
        first = date.fromisoformat(points[0][0])
        span = (date.fromisoformat(points[-1][0]) - first).days
        if first <= start + timedelta(days=2):
            return {"level": "full", "text": f"Full {window_days}-day history ({len(points)} observations)"}
        return {"level": "partial", "text": f"Partial history: {len(points)} observations over {span} day(s), since {first.isoformat()}"}
    # provider: dated price changes; coverage starts at the earliest record the provider gave
    if not points and not earliest_known:
        return {"level": "unavailable", "text": "Historical data unavailable"}
    first = date.fromisoformat(earliest_known or points[0][0])
    if first <= start:
        return {"level": "full", "text": f"Full {window_days}-day history (provider records since {first.isoformat()})"}
    return {"level": "partial", "text": f"Partial history: provider records start {first.isoformat()}"}


def series_stats(points: list[tuple[str, float]]) -> dict:
    prices = [p for _, p in points]
    if not prices:
        return {"lowest": None, "highest": None, "average": None, "most_recent": None, "observations": 0, "dates": []}
    return {"lowest": min(prices), "highest": max(prices), "average": round(sum(prices) / len(prices), 2),
            "most_recent": points[-1][1], "most_recent_date": points[-1][0], "observations": len(prices),
            "dates": [d for d, _ in points]}


def provider_series(db, l: Listing, window_days: int) -> list[dict]:
    """Imported history for this listing, one series per provider. Only ever for the listing's own
    marketplace + product reference (e.g. this Amazon ASIN): never copied to another store."""
    from datetime import date
    from sqlalchemy import select
    from ..db import HistoricalPriceRecord, HistoryFetch
    from .price_history import PROVIDER, asin_of
    ref = asin_of(l) if l.store.startswith("amazon") else None
    if not ref:
        return []
    norm_store = "amazon.in" if l.store == "amazon-in" else l.store
    rows = db.scalars(select(HistoricalPriceRecord).where(
        HistoricalPriceRecord.provider == PROVIDER, HistoricalPriceRecord.marketplace == norm_store,
        HistoricalPriceRecord.product_ref == ref).order_by(HistoricalPriceRecord.observed_at)).all()
    fetch = db.scalars(select(HistoryFetch).where(HistoryFetch.provider == PROVIDER, HistoryFetch.marketplace == norm_store,
                                                  HistoryFetch.product_ref == ref).order_by(HistoryFetch.id.desc())).first()
    if not rows and not fetch:
        return []
    start = (date.today() - timedelta(days=window_days)).isoformat() if window_days and window_days > 0 else "0000-01-01"
    all_pts = [(r.observed_at[:10], r.price) for r in rows]
    in_window = [(d, p) for d, p in all_pts if d >= start]
    ps = ((fetch.summary or {}).get("provider_summary") or {}) if fetch else {}
    first_check = ps.get("first_check") or (all_pts[0][0] if all_pts else None)
    last_check = ps.get("last_check")
    cov = coverage(in_window, window_days, "provider", first_check) if rows else \
        {"level": "unavailable", "text": f"Historical data unavailable: {fetch.message}"}
    # Chart line: a price holds until the next change, so carry the price in effect at the start of
    # the window forward, and hold the latest price up to the provider's last check. Not new data:
    # these carried points are marked and never counted as observations.
    line = [{"date": d, "price": p, "carried": False} for d, p in in_window]
    before = [(d, p) for d, p in all_pts if d < start]
    if before and (not line or line[0]["date"] > start):
        line.insert(0, {"date": start, "price": before[-1][1], "carried": True})
    end_day = (last_check or "")[:10]
    if line and end_day and end_day > line[-1]["date"]:
        line.append({"date": end_day, "price": line[-1]["price"], "carried": True})
    return [{
        "kind": "provider", "provider": PROVIDER, "source_label": PROVIDER_LABELS[PROVIDER],
        "marketplace": l.store, "product_ref": ref, "status": fetch.status if fetch else "found",
        "message": fetch.message if fetch else None,
        "retrieved_at": as_utc(fetch.retrieved_at).isoformat() if fetch else None,
        "points": [{"date": d, "price": p} for d, p in in_window],
        "line": line,
        "held_price": line[-1]["price"] if line and not in_window else None,
        "records": [{"time": d, "price": p, "source": PROVIDER, "source_label": PROVIDER_LABELS[PROVIDER]} for d, p in all_pts][-200:],
        "coverage": cov,
        "stats": {**series_stats(in_window),
                  "time_weighted_average": time_weighted_average(all_pts, start, last_check),
                  "checks": ps.get("checks"), "first_check": first_check, "last_check": last_check},
        "provider_reported": {k: ps.get(k) for k in ("lowest_price", "lowest_price_date", "highest_price",
                                                       "highest_price_date", "average_price", "checks") if ps.get(k) is not None},
        "provider_url": ps.get("price_history_url"),
        "note": ("Price changes reported by the provider, which checks the listed price about daily"
                 + (f" ({ps['checks']} checks)" if ps.get("checks") else "")
                 + ". A price holds until the next change. Coupons, bank offers and delivery are not included."),
    }]


def time_weighted_average(points: list[tuple[str, float]], start: str, last_check: str | None) -> float | None:
    """Average price per day over the window, using the provider's change points: each price counts
    for the days it was in effect (until the next change, up to the provider's last check)."""
    from datetime import date
    if not points or not last_check:
        return None
    end = date.fromisoformat(last_check[:10])
    s = date.fromisoformat(start)
    total, days = 0.0, 0
    for i, (d, p) in enumerate(points):
        a = max(date.fromisoformat(d), s)
        b = date.fromisoformat(points[i + 1][0]) if i + 1 < len(points) else end + timedelta(days=1)
        n = (b - a).days
        if n > 0:
            total += p * n
            days += n
    return round(total / days, 2) if days else None


def own_series(l: Listing, window_days: int) -> dict:
    from datetime import date
    start = (date.today() - timedelta(days=window_days)) if window_days and window_days > 0 else date(1970, 1, 1)
    daily: dict[str, float] = {}
    sources: dict[str, str] = {}
    records: list[dict] = []
    for s in sorted(l.snapshots, key=lambda s: as_utc(s.captured_at)):
        d = as_utc(s.captured_at).date()
        if d >= start:
            daily[d.isoformat()] = s.price
            sources[d.isoformat()] = s.source
            records.append({
                "time": as_utc(s.captured_at).isoformat(timespec="minutes"),
                "price": s.price,
                "source": s.source,
                "source_label": SOURCE_LABELS.get(s.source, s.source),
            })
    pts = sorted(daily.items())
    demo = any(v == "demo" for v in sources.values())
    return {"kind": "own", "provider": "cartwise", "marketplace": l.store,
            "source_label": "Demo sample data (not real)" if demo else "CartWise Records (collected by CartWise AI)",
            "points": [{"date": d, "price": p} for d, p in pts],
            "records": records[-200:],
            "coverage": coverage(pts, window_days or 30, "own"),
            "stats": {**series_stats(pts), "total_observations": len(records),
                      "first_date": pts[0][0] if pts else None,
                      "last_date": pts[-1][0] if pts else None},
            "retrieved_at": as_utc(l.last_checked).isoformat() if l.last_checked else None}


def full_listing_history(l: Listing, db=None, window_days: int | None = None) -> dict:
    """Own observations + imported provider history for one listing, each kept as its own series."""
    from ..config import HISTORY_LOOKBACK_DAYS
    window = HISTORY_LOOKBACK_DAYS if window_days is None else window_days
    h = listing_history(l)
    series = (provider_series(db, l, window) if db is not None else []) + [own_series(l, window)]
    h["series"] = series
    h["window_days"] = window
    best = next((s for s in series if s["coverage"]["level"] != "unavailable"), series[-1])
    h["coverage"] = best["coverage"]
    if best["kind"] == "provider" and best["stats"]["observations"]:
        pts = [p["price"] for p in best["points"]]
        h["verdict"] = deal_verdict(pts, l.price, window, len(pts), best["points"][0]["date"],
                                    best["stats"].get("time_weighted_average")) + \
            " (based on " + best["source_label"] + ")"
    return h


def history(product: Product, db=None, window_days: int | None = None) -> list[dict]:
    return [full_listing_history(l, db, window_days) for l in product.listings]
