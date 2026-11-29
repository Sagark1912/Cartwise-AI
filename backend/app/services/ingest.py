"""Saving a product page into the database: listing, reviews and a price snapshot."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import CanonicalProduct, Listing, ListingVariantMatch, PriceSnapshot, Product, ProductIdentifier, Review
from ..schemas import ProductIn
from . import ai_match, matching
from .attributes import attributes_from, identifiers_from, variant_family
from .textnorm import review_key

SNAPSHOT_EVERY = timedelta(hours=1)


def as_utc(dt: datetime) -> datetime:
    """SQLite returns naive datetimes; treat them as UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def parse_date(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip()
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(value[:40], fmt).date().isoformat()
        except ValueError:
            continue
    # e.g. "Reviewed in India on 12 March 2026"
    parts = value.split(" on ")
    if len(parts) > 1:
        return parse_date(parts[-1])
    return None


ORIGIN_RANK = {"page": 4, "search": 3, "web": 2, "demo": 1}
SNAPSHOT_SOURCE = {"page": "page", "search": "search", "web": "web", "demo": "demo"}


def normalise_availability(value: str | None) -> str | None:
    if not value:
        return None
    v = value.lower().replace("https://schema.org/", "").replace("http://schema.org/", "")
    if "outofstock" in v.replace(" ", "") or "out of stock" in v or "unavailable" in v or "sold out" in v             or "soldout" in v.replace(" ", ""):
        return "out_of_stock"
    if "preorder" in v.replace("-", "").replace(" ", ""):
        return "preorder"
    if "instock" in v.replace(" ", "") or "in stock" in v or "available" in v or "limitedavailability" in v:
        return "in_stock"
    return "unknown"


def merge_specs(product: Product, specs: dict[str, str], store: str) -> None:
    """Keep every spec a page states, with the store it came from. Never invent values."""
    if not specs:
        return
    current = dict(product.specs or {})
    for k, v in specs.items():
        k, v = " ".join(str(k).split())[:60].strip(" :"), " ".join(str(v).split())[:200]
        if not k or not v or len(current) >= 80:
            continue
        if k not in current:
            current[k] = {"value": v, "source": store}
        elif (current[k].get("source", "").split(" (")[0] != store
              and current[k]["value"].lower().replace(" ", "") != v.lower().replace(" ", "")
              and not any(c["source"] == store for c in current[k].get("conflicts", []))):
            # another store states a different value: keep both, mark the spec as conflicting
            current[k] = {**current[k], "conflicts": current[k].get("conflicts", []) + [{"value": v, "source": store}]}
    product.specs = current  # reassign so SQLAlchemy saves the JSON change


def canonical_for(db: Session, brand: str | None, title: str, category: str,
                  model: str | None = None) -> CanonicalProduct:
    """The product family (all colours/variants of one model). Grouped by brand + model number when
    one is known, so "Sony WH-1000XM5 ... Black" and "Sony WH-1000XM5 ... Midnight Blue" from
    different stores land in the same family even though their titles are worded differently."""
    base = matching.base_model(model, title)
    if base and brand:
        for v in db.scalars(select(Product).where(Product.brand == brand, Product.canonical_id.is_not(None))):
            if matching.base_model(v.model, v.title) == base:
                return v.canonical
    family = variant_family(title)[:300]
    c = db.scalar(select(CanonicalProduct).where(CanonicalProduct.brand == brand, CanonicalProduct.family == family))
    if c is None:
        c = CanonicalProduct(brand=brand, family=family, category=category)
        db.add(c)
        db.flush()
    return c


def regroup_by_model(db: Session) -> int:
    """Put variants of the same brand + model number into one family. Fixes families created before
    grouping used model numbers (each store's differently worded title made its own family).
    Only the family changes: which listings count as the exact variant is untouched."""
    first: dict[tuple[str, str], int] = {}
    moved = 0
    for v in db.scalars(select(Product).where(Product.canonical_id.is_not(None)).order_by(Product.id)):
        base = matching.base_model(v.model, v.title)
        if not base or not v.brand:
            continue
        key = (v.brand, base)
        if key not in first:
            first[key] = v.canonical_id
        elif v.canonical_id != first[key]:
            v.canonical_id = first[key]
            moved += 1
    if moved:
        db.commit()
    return moved


def record_match(db: Session, listing_id: int, variant_id: int, confidence: str, reasons: list[str]) -> None:
    row = db.scalar(select(ListingVariantMatch).where(ListingVariantMatch.listing_id == listing_id,
                                                      ListingVariantMatch.variant_id == variant_id))
    if row is None:
        db.add(ListingVariantMatch(listing_id=listing_id, variant_id=variant_id, confidence=confidence,
                                   score={"reference": 1, "exact": 1, "probable": 0.9, "uncertain": 0.5}.get(confidence, 0),
                                   reasons=reasons[:12]))


def merge_identity(product: Product, ids: dict, attrs: dict, store: str) -> None:
    have = {(i.id_type, i.value) for i in product.identifiers}
    for t, v in ids.items():
        if (t, v) not in have:
            product.identifiers.append(ProductIdentifier(id_type=t, value=str(v)[:120], source=store))
    merged = dict(product.attributes or {})
    for k, v in attrs.items():
        merged.setdefault(k, v)     # never overwrite: a matched variant can't change configuration
    product.attributes = merged


def ingest(db: Session, p: ProductIn, history: list[tuple[str, float]] | None = None,
           origin: str = "page", product: Product | None = None) -> Listing:
    """Save one store listing. `product` forces the match (used for search results that were
    already asked for this exact product). `origin` says how CartWise saw it:
    page (user opened it), search (listed on a search page), web (web search), demo."""
    category = product.category if product else matching.detect_category(p.title, p.category)
    ids = identifiers_from(p.specs, p.url, p.model, p.identifiers)
    attrs = attributes_from(p.title, p.specs, category)
    listing = db.scalar(select(Listing).where(Listing.url == p.url))
    if listing is None:
        key = matching.key_for(p.title, p.brand, p.model)
        conf, reasons, uncertain = "reference", ["First listing seen for this variant"], []
        if product is not None:
            # a caller asked for this product (e.g. web search); still refuse on a hard conflict
            c, _, r = matching.assess(key, ids, attrs, product)
            if c == "none":
                product = None
            else:
                conf, reasons = c, r
        family = None
        if product is None:
            product, c, _, r, uncertain = matching.match_variant(db, key, category, ids, attrs)
            if product is not None:
                conf, reasons = c, r
        if product is None and uncertain:
            # Close call the rules can't settle: ask the AI (only text from the two listings is used)
            new = {"title": p.title, "store": p.store, "price": p.price, "attrs": attrs, "model": key["model"]}
            for i, (cand, score, why) in enumerate(uncertain[:2]):
                verdict = ai_match.judge(db, new, cand)
                if not verdict:
                    continue
                note = f"AI check: {'same model' if verdict['same_model'] else 'different model'}" \
                       f"{', same variant' if verdict['same_model'] and verdict['same_variant'] == 'yes' else ''}" \
                       f" ({verdict['reason']})"
                uncertain[i] = (cand, score, why + [note])
                if verdict["same_model"] and verdict["same_variant"] == "yes":
                    product, conf, reasons = cand, "probable", why + [note]
                    break
                if verdict["same_model"] and family is None:
                    family = cand.canonical
        if product is None:
            product = Product(title=p.title, title_norm=key["title_norm"], brand=key["brand"],
                              model=key["model"], category=category, specs={}, attributes={},
                              canonical=family or canonical_for(db, key["brand"], p.title, category, key["model"]))
            db.add(product)
            db.flush()
        listing = Listing(product_id=product.id, store=p.store, url=p.url, title=p.title, origin=origin,
                          match_confidence=conf)
        db.add(listing)
        db.flush()
        record_match(db, listing.id, product.id, conf, reasons)
        for cand, _score, why in uncertain:
            if cand.id != product.id:
                record_match(db, listing.id, cand.id, "uncertain", why)
    elif ORIGIN_RANK.get(origin, 0) > ORIGIN_RANK.get(listing.origin or "page", 0):
        listing.origin = origin
    product = listing.product or product
    if product is not None and product.category == "general" and category != "general" and origin == "page":
        product.category = category
    if product is not None and origin == "page" and not product.model and p.model:
        product.model = matching.norm_model(p.model)

    if origin == "page" or not listing.title:
        listing.title = p.title
    for field in ("price", "currency", "delivery_fee", "delivery_days", "delivery_text", "seller", "seller_rating",
                  "rating", "rating_count", "image", "list_price", "warranty", "returns_policy"):
        value = getattr(p, field)
        if value is not None:
            setattr(listing, field, value)
    avail = normalise_availability(p.availability)
    if avail:
        listing.availability = avail
    if p.offers:
        listing.offers = [{"type": str(o.get("type", "other"))[:20], "text": str(o.get("text", ""))[:300]}
                          for o in p.offers if o.get("text")][:20]
    listing.retailer_product_id = (ids.get("asin") or ids.get("fsn") or ids.get("croma_sku")
                                   or ids.get("rd_sku") or listing.retailer_product_id)
    listing.last_checked = datetime.now(timezone.utc)
    db.flush()
    if product is not None:
        merge_specs(product, p.specs, p.store)
        merge_identity(product, ids, attrs, p.store)

    if p.reviews:
        # Pages show different subsets of reviews; keep them all (deduplicated), newest page data wins.
        known = {((r.author or "").lower(), (r.text or "")[:80].lower()): r for r in listing.reviews}
        for r in p.reviews:
            if not r.text.strip() and r.rating is None:
                continue
            key = ((r.author or "").lower(), r.text.strip()[:80].lower())
            row = known.get(key)
            if row is None:
                if len(listing.reviews) >= 400:
                    continue
                row = Review(text=r.text.strip()[:4000], review_key=review_key(r.author, r.text),
                             source_url=p.url)
                listing.reviews.append(row)
                known[key] = row
            row.rating, row.review_date, row.helpful = r.rating, parse_date(r.date), r.helpful or 0
            row.author, row.verified, row.reviewer_reviews = r.author, r.verified, r.reviewer_reviews
            row.title = (r.title or None) and r.title[:300]
            row.variant_text = (r.variant or None) and r.variant[:200]

    if history and not listing.snapshots:
        for d, price in history:
            captured = datetime.fromisoformat(d).replace(hour=12, tzinfo=timezone.utc)
            listing.snapshots.append(PriceSnapshot(price=price, captured_at=captured, source="demo"))

    if p.price is not None:
        last = listing.snapshots[-1] if listing.snapshots else None
        now = datetime.now(timezone.utc)
        if last is None or last.price != p.price or now - as_utc(last.captured_at) > SNAPSHOT_EVERY:
            if not (last and last.source == "demo" and last.price == p.price):
                listing.snapshots.append(PriceSnapshot(price=p.price, captured_at=now,
                                                       source=SNAPSHOT_SOURCE.get(origin, "page")))
    db.flush()
    return listing
