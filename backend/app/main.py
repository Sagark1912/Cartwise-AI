"""CartWise AI backend.

Run from the backend folder:  uvicorn app.main:app --reload --port 8000
API docs at http://localhost:8000/docs
"""
import logging

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .db import AdviceSession, Listing, Product, engine, get_db, init_db
from .schemas import ProductIn, RecommendIn, SearchPageIn
from .services import ai_compare, llm, matching, price_history, prices, questionnaire, reviews, sources, web_search
from .services import recommend as recommend_svc
from .services import specs as specs_svc
from .services.ingest import ingest

logging.basicConfig(level=logging.INFO)
app = FastAPI(title="CartWise AI", version="0.3.0")
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^(chrome-extension://.*|http://localhost(:\d+)?|http://127\.0\.0\.1(:\d+)?)$",
    allow_methods=["*"], allow_headers=["*"],
)
init_db()


def _regroup_families():
    """Older data: put variants of the same model (e.g. a Black and a Blue WH-1000XM5 seen on
    different stores) into one family, so Compare can show them as the same model."""
    from .db import SessionLocal
    from .services.ingest import regroup_by_model
    try:
        with SessionLocal() as db:
            moved = regroup_by_model(db)
        if moved:
            logging.getLogger("cartwise").info("Grouped %d variant(s) into their model's family", moved)
    except SQLAlchemyError:
        logging.getLogger("cartwise").exception("Couldn't regroup product families")


_regroup_families()

# The fictional demo stores, plus the extension files so the side panel can be previewed in a
# normal tab at /dev/extension/sidepanel/index.html?dev=sonix-pulse-300
if config.DEMO_STORE_DIR.exists():
    app.mount("/demo-store", StaticFiles(directory=config.DEMO_STORE_DIR, html=True), name="demo-store")
if config.EXTENSION_DIR.exists():
    app.mount("/dev/extension", StaticFiles(directory=config.EXTENSION_DIR, html=True), name="extension")


def get_product(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(404, "Product not found")
    return product


def with_names(items: list[dict]) -> list[dict]:
    for i in items:
        i["store_name"] = sources.store_name(i["store"])
    return items


@app.exception_handler(SQLAlchemyError)
async def database_error(request, exc):
    logging.getLogger("cartwise").exception("Database error on %s", request.url.path)
    return JSONResponse(status_code=503, content={"detail": "CartWise's database had a problem with this request. "
                                                            "Nothing was lost; please try again."})


@app.get("/api/health")
def health():
    from .migrations import schema_version
    return {"ok": True, "llm": llm.enabled(), "llm_provider": llm.provider(),
            "database": {"provider": "postgresql" if config.IS_POSTGRES else "sqlite",
                         "path": str(config.SQLITE_DB_PATH) if config.IS_SQLITE else None,
                         "schema_version": schema_version(engine)},
            "price_history_provider": "aipricehistory" if config.AIPRICEHISTORY_API_KEY else None}


def price_summary(product: Product, listing_id: int) -> dict:
    """Short facts for the on-page CartWise card: this page's price vs the lowest found."""
    offers = with_names(prices.offers(product))
    here = next((o for o in offers if o["listing_id"] == listing_id), None)
    lowest = next((o for o in offers if o["is_lowest"]), None)
    saving = round(here["total"] - lowest["total"], 2) if here and lowest and here["total"] and lowest["total"] else 0
    return {"stores": len(offers), "here_total": here and here["total"], "currency": here and here["currency"],
            "lowest": lowest and {k: lowest[k] for k in ("store_name", "total", "url", "origin")},
            "saving": max(saving, 0)}


@app.post("/api/match")
def match(page: ProductIn, db: Session = Depends(get_db)):
    """Save the page the user is viewing, then add other-store offers from the demo catalog."""
    demo = sources.is_demo_store(page.store)
    if not demo:
        page.store = sources.store_id_from_url(page.url)
    listing = ingest(db, page, history=sources.demo_history(page.url) if demo else None)
    specs_svc.enrich_from_text(db, listing.product, page.description, page.store)
    for other in sources.discover(page):
        ingest(db, other, history=sources.demo_history(other.url), origin="demo")
    db.commit()
    product = listing.product
    return {"product_id": product.id, "listing_id": listing.id, "title": product.title,
            "category": product.category, "demo": demo, **price_summary(product, listing.id)}


@app.post("/api/products/{product_id}/discover")
def discover(product_id: int, listing_id: int | None = None, db: Session = Depends(get_db)):
    """Look for the same product on other stores (live web search), plus one-click store searches."""
    product = get_product(db, product_id)
    here = db.get(Listing, listing_id) if listing_id else None
    present = {l.store for l in product.listings}
    links = [] if any(sources.is_demo_store(s) for s in present) else sources.search_links(product.title, exclude=present)
    if any(sources.is_demo_store(s) for s in present):
        status, added = "demo", 0
    else:
        status, offers = web_search.find_offers(product.id, product.title, product.brand, product.model,
                                                here.url if here else "")
        added = 0
        for o in offers:
            if o.store not in present:
                ingest(db, o, origin="web", product=product)
                present.add(o.store)
                added += 1
        db.commit()
        db.refresh(product)
    return {"status": status, "message": web_search.STATUS_TEXT.get(status, ""), "added": added,
            "search_links": links, **price_summary(product, here.id if here else -1)}


@app.get("/api/products/{product_id}/prices")
def product_prices(product_id: int, db: Session = Depends(get_db)):
    product = get_product(db, product_id)
    return {"product_id": product.id, "title": product.title,
            "offers": with_names(prices.offers(product)), "history": with_names(prices.history(product, db))}


@app.get("/api/products/{product_id}/reviews")
def product_reviews(product_id: int, db: Session = Depends(get_db)):
    return reviews.analyse_product(get_product(db, product_id), sources.store_name, db=db)


def platforms_checked(product: Product) -> dict:
    how = {"page": "You opened the product page", "search": "Listed on a search results page you opened",
           "web": "Found by web search", "demo": "Demo store"}
    checked = [{"store": l.store, "store_name": sources.store_name(l.store), "url": l.url,
                "how": how.get(l.origin or "page", l.origin), "price": l.price,
                "last_seen": prices.offer_dict(l)["last_seen"], "reviews_read": len(l.reviews)}
               for l in product.listings]
    present = {l.store for l in product.listings}
    demo = any(sources.is_demo_store(s) for s in present)
    not_checked = [] if demo else sources.search_links(product.title, exclude=present)
    return {"checked": checked, "not_checked": not_checked,
            "web_search": "enabled" if web_search.enabled() else "not available on the current AI plan"}


def match_report(db: Session, product: Product) -> dict:
    """How each listing was matched to this variant, plus possible matches kept OUT of the comparison."""
    from .db import ListingVariantMatch
    own = []
    for l in product.listings:
        m = db.scalar(select(ListingVariantMatch).where(ListingVariantMatch.listing_id == l.id,
                                                        ListingVariantMatch.variant_id == product.id))
        own.append({"listing_id": l.id, "store_name": sources.store_name(l.store), "confidence": l.match_confidence,
                    "reasons": (m.reasons if m else [])[:6]})
    unc = []
    for m in db.scalars(select(ListingVariantMatch).where(ListingVariantMatch.variant_id == product.id,
                                                          ListingVariantMatch.confidence == "uncertain")):
        l = db.get(Listing, m.listing_id)
        if l and l.product_id != product.id:
            unc.append({"listing_id": l.id, "store_name": sources.store_name(l.store), "title": l.title, "url": l.url,
                        "price": l.price, "reasons": m.reasons[:6]})
    return {"listings": own, "uncertain": unc}


RELATION_TEXT = {
    "other_variant": "Same model, different variant",
    "variant_unconfirmed": "Same model; this page doesn't say which variant",
    "possible_match": "Possible match: needs checking",
}


def related_offers(db: Session, product: Product) -> list[dict]:
    """Listings of the same MODEL that aren't confirmed as this exact variant: other colours/variants
    in the product family, and listings kept out as uncertain matches. Shown on Compare with a clear
    label; never counted as this variant's price."""
    from .db import ListingVariantMatch
    from .services.attributes import compare as compare_attrs
    mine = matching.variant_attrs(product)
    demo = any(sources.is_demo_store(l.store) for l in product.listings)
    seen = {l.id for l in product.listings}
    out = []

    def add(l: Listing, relation: str, note: str, variant: Product):
        if l.id in seen or sources.is_demo_store(l.store) != demo:
            return
        seen.add(l.id)
        o = prices.offer_dict(l)
        o.update(relation=relation, relation_text=RELATION_TEXT[relation], variant_note=note,
                 variant_id=variant.id, variant_title=variant.title)
        out.append(o)

    siblings = [v for v in (product.canonical.variants if product.canonical else []) if v.id != product.id]
    for v in siblings:
        _, conflicts = compare_attrs(mine, matching.variant_attrs(v))
        relation = "other_variant" if conflicts else "variant_unconfirmed"
        note = "; ".join(conflicts) if conflicts else "Colour/variant isn't stated on one of the pages."
        for l in v.listings:
            add(l, relation, note, v)
    for m in db.scalars(select(ListingVariantMatch).where(ListingVariantMatch.variant_id == product.id,
                                                          ListingVariantMatch.confidence == "uncertain")):
        l = db.get(Listing, m.listing_id)
        if l is not None:
            add(l, "possible_match", "; ".join((m.reasons or [])[-3:]), l.product)
    out.sort(key=lambda o: (o["total"] is None, o["total"] or 0))
    return with_names(out)


def store_matrix(product: Product, related: list[dict] | None = None) -> list[dict]:
    """The four research stores: which have an exact/probable listing, which only have the same model
    in another variant ("related"), and which don't (never invented)."""
    present = {}
    for l in product.listings:
        present.setdefault(l.store, l)
    related_stores = {o["store"] for o in related or []}
    rows = []
    for store, _ in sources.SEARCH_STORES:
        l = present.get(store)
        found = l and l.match_confidence in ("reference", "exact", "probable")
        rows.append({"store": store, "store_name": sources.store_name(store),
                     "status": "found" if found else ("related" if store in related_stores else "not_checked"),
                     "listing_id": l.id if l else None, "confidence": l.match_confidence if l else None,
                     "search_url": next(x["url"] for x in sources.search_links(product.title, exclude=set()) if x["store"] == store)})
    for store, l in present.items():
        if store not in sources.RESEARCH_STORES:
            rows.append({"store": store, "store_name": sources.store_name(store), "status": "found",
                         "listing_id": l.id, "confidence": l.match_confidence, "search_url": None})
    return rows


@app.get("/api/products/{product_id}/research")
def research(product_id: int, db: Session = Depends(get_db)):
    """Everything CartWise knows about a product, with sources: the research report."""
    product = get_product(db, product_id)
    # Amazon listings: load the provider's 30-day history (cached; skipped when no key is set)
    history_status = []
    for l in product.listings:
        if l.store.startswith("amazon") and not sources.is_demo_store(l.store):
            history_status.append({"listing_id": l.id, "store": l.store, **price_history.fetch_for_listing(db, l)})
    db.refresh(product)
    latest = db.scalars(select(AdviceSession).where(AdviceSession.product_id == product.id)
                        .order_by(AdviceSession.id.desc())).first()
    related = related_offers(db, product)
    return {
        "product": {"id": product.id, "variant_id": product.id, "title": product.title, "brand": product.brand,
                    "model": product.model, "category": product.category,
                    "image": next((l.image for l in product.listings if l.image), None),
                    "attributes": product.attributes or {},
                    "identifiers": [{"type": i.id_type, "value": i.value, "source": sources.store_name(i.source or "")}
                                    for i in product.identifiers if i.id_type not in ("mpn_full",)],
                    "family": product.canonical.family if product.canonical else None,
                    "other_variants": [{"id": v.id, "title": v.title, "attributes": v.attributes or {}}
                                       for v in (product.canonical.variants if product.canonical else []) if v.id != product.id][:6]},
        "matches": match_report(db, product),
        "stores": store_matrix(product, related),
        "related_offers": related,
        "specs": specs_svc.specs_with_sources(product, sources.store_name),
        "offers": with_names(prices.offers(product)),
        "history": with_names(prices.history(product, db)),
        "history_status": history_status,
        "reviews": reviews.analyse_product(product, sources.store_name, db=db),
        "platforms": platforms_checked(product),
        "advice": latest.result if latest else None,
        "ai": {"enabled": llm.enabled(), "provider": llm.provider()},
    }


@app.post("/api/search-page")
def search_page(page: SearchPageIn, db: Session = Depends(get_db)):
    """Products listed on a search results page the user is viewing become research candidates."""
    store = sources.store_id_from_url(page.url)
    hint = matching.detect_category(page.query) if page.query else "general"
    added = []
    for item in page.items[:60]:
        if not item.title or not item.url.startswith(("http://", "https://")):
            continue
        cat = matching.detect_category(item.title)
        p_in = ProductIn(store=store, url=item.url, title=item.title, price=item.price, list_price=item.list_price,
                         rating=item.rating, rating_count=item.rating_count, image=item.image,
                         category=cat if cat != "general" else (hint if hint != "general" else None))
        listing = ingest(db, p_in, origin="search")
        added.append(listing.product_id)
    db.commit()
    return {"store": store, "query": page.query, "category": hint, "added": len(added),
            "products": len(set(added))}


@app.get("/api/products/{product_id}/questions")
def product_questions(product_id: int, db: Session = Depends(get_db)):
    product = get_product(db, product_id)
    return questionnaire.questions_for(db, product)


@app.post("/api/recommend")
def recommend(body: RecommendIn, db: Session = Depends(get_db)):
    product = get_product(db, body.product_id)
    result = recommend_svc.recommend(db, product, body.answers)
    if "error" in result:
        raise HTTPException(422, result["error"])
    db.add(AdviceSession(product_id=product.id, answers=body.answers, result=result))
    db.commit()
    return result


@app.get("/api/products/{product_id}/compare")
def compare(product_id: int, db: Session = Depends(get_db)):
    """Comparison dashboard: every researched product in this category, judged on the same evidence.
    Uses the buyer's latest answers for this product when there are any."""
    product = get_product(db, product_id)
    latest = db.scalars(select(AdviceSession).where(AdviceSession.product_id == product.id)
                        .order_by(AdviceSession.id.desc())).first()
    weights, require, budget = {}, {}, None
    if latest:
        qset = questionnaire.questions_for(db, product)
        weights, require, budget, _ = recommend_svc.parse_answers(qset["questions"], latest.answers)
    products = db.scalars(select(Product).where(Product.category == product.category)
                          .order_by(Product.id.desc())).all()
    products = [product] + [p for p in products if p.id != product.id and sources.same_world(p, product)][:recommend_svc.MAX_CANDIDATES - 1]
    rows = []
    for p in products:
        e = recommend_svc.evaluate_product(p, product.category, weights, require, db)
        if not e:
            continue
        s = recommend_svc.summary(e, budget)
        s["stores_count"] = len(e["stores"])
        s["strengths"] = [c["label"] for c in s["criteria"] if c["score"] is not None and c["score"] >= 0.58][:4]
        s["weaknesses"] = [c["label"] for c in s["criteria"] if c["score"] is not None and c["score"] <= 0.45][:4]
        s["requirement_issues"] = e["failures"]
        rows.append(s)
    return {
        "category": product.category,
        "personalised": latest is not None,
        "budget": budget,
        "products": rows,
        "ai_analysis": ai_compare.analyse_comparison(db, product, rows, budget),
    }


@app.get("/api/products/{product_id}/insights")
def product_insights(product_id: int, db: Session = Depends(get_db)):
    """Gemini-powered product insights and price intelligence."""
    from .services import ai_insights
    product = get_product(db, product_id)
    return ai_insights.analyse_product_insights(db, product)


@app.get("/api/products/{product_id}/history")
def product_history(product_id: int, days: int = 30, db: Session = Depends(get_db)):
    """Price history for a product, with selectable window (days=7, 30, 90, or 0 for all)."""
    product = get_product(db, product_id)
    return {"product_id": product.id, "days": days, "history": with_names(prices.history(product, db, window_days=days))}


@app.post("/api/listings/{listing_id}/history/refresh")
def refresh_history(listing_id: int, db: Session = Depends(get_db)):
    """Re-ask the history provider for this listing (still respects the error back-off)."""
    listing = db.get(Listing, listing_id)
    if listing is None:
        raise HTTPException(404, "Listing not found")
    return price_history.fetch_for_listing(db, listing, force=True)


@app.get("/api/history/usage")
def history_usage():
    """AIPriceHistory weekly allowance (the get_usage tool is free)."""
    return price_history.usage()


@app.on_event("startup")
def _start_price_tracking():
    from jobs.snapshot import start_scheduler
    start_scheduler()


@app.get("/api/jobs")
def jobs_status(db: Session = Depends(get_db)):
    from .db import Job
    rows = db.scalars(select(Job).order_by(Job.id.desc()).limit(10)).all()
    return [{"id": j.id, "kind": j.kind, "status": j.status, "detail": j.detail,
             "started_at": j.started_at.isoformat() if j.started_at else None,
             "finished_at": j.finished_at.isoformat() if j.finished_at else None} for j in rows]
