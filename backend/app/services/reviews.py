"""Review research: credibility of every review, the most useful positive/negative reviews,
what buyers say about each criterion, and an AI summary of the credible reviews."""
import re

from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

from ..db import Product, Review
from . import credibility, llm
from .criteria import criteria_for
from .signals import review_signals

_vader = SentimentIntensityAnalyzer()
MIN_FOR_ANALYSIS = 3


def sentiment(text: str) -> float:
    return _vader.polarity_scores(text or "")["compound"]


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"[.!?\n]+", text or "") if s.strip()]


def criterion_scores(reviews: list[Review], category: str) -> dict[str, dict]:
    """0..1 per criterion from sentences that mention it (None if never mentioned)."""
    crit = criteria_for(category)
    hits: dict[str, list[float]] = {c["key"]: [] for c in crit}
    for r in reviews:
        star = 0.0 if r.rating is None else (r.rating - 3) / 2
        for sent in _sentences(r.text):
            low = sent.lower()
            for c in crit:
                if any(re.search(rf"\b{re.escape(w)}\b", low) for w in c["words"]):
                    hits[c["key"]].append(0.6 * sentiment(sent) + 0.4 * star)
    labels = {c["key"]: c["label"] for c in crit}
    return {k: {"label": labels[k], "score": round((sum(v) / len(v) + 1) / 2, 3) if v else None, "mentions": len(v)}
            for k, v in hits.items()}


def review_dict(r: Review, store_name: str, verdict: dict | None = None) -> dict:
    d = {"id": r.id, "rating": r.rating, "title": r.title, "text": r.text, "date": r.review_date, "helpful": r.helpful,
         "author": r.author, "verified": r.verified, "variant": r.variant_text, "store": r.listing.store,
         "store_name": store_name, "source_url": r.source_url or r.listing.url}
    if verdict:
        d.update(credibility=verdict["label"], reasons=verdict["reasons"], signals=verdict["signals"],
                 usefulness=verdict["usefulness"], similarity_group=verdict["group"])
    return d


def fallback_summary(aspects: dict[str, dict], credible_count: int) -> dict:
    mentioned = {k: v for k, v in aspects.items() if v["score"] is not None and v["mentions"] >= 2}
    praised = [v["label"] for _, v in sorted(mentioned.items(), key=lambda x: -x[1]["score"]) if v["score"] >= 0.6][:3]
    complaints = [v["label"] for _, v in sorted(mentioned.items(), key=lambda x: x[1]["score"]) if v["score"] <= 0.45][:3]
    parts = []
    if praised:
        parts.append("Buyers mostly praise " + ", ".join(praised))
    if complaints:
        parts.append("common complaints are about " + ", ".join(complaints))
    summary = ("; ".join(parts) + ".") if parts else "Not enough review detail to summarise yet."
    return {"summary": summary[0].upper() + summary[1:], "praised": praised, "complaints": complaints,
            "based_on": credible_count}


def themes(aspects: dict[str, dict]) -> dict:
    mentioned = {k: v for k, v in aspects.items() if v["score"] is not None and v["mentions"] >= 2}
    pos = sorted(mentioned.items(), key=lambda x: -x[1]["score"])
    neg = sorted(mentioned.items(), key=lambda x: x[1]["score"])
    return {"positive": [f"{v['label']} ({v['mentions']} mentions)" for _, v in pos if v["score"] >= 0.6][:4],
            "complaints": [f"{v['label']} ({v['mentions']} mentions)" for _, v in neg if v["score"] <= 0.45][:4]}


def _top(pairs, positive: bool):
    def rank(pv):
        return (pv[1]["label"] != "genuine", -pv[1]["usefulness"])
    if positive:
        return sorted([(r, v) for r, v in pairs if (r.rating or 0) >= 4 and sentiment(r.text) > -0.3], key=rank)[:5]
    return sorted([(r, v) for r, v in pairs if (r.rating is not None and r.rating <= 2) or
                   ((r.rating or 3) <= 3 and sentiment(r.text) < -0.4)], key=rank)[:5]


def _persist(db, product: Product, pairs, groups_out) -> None:
    """Store credibility results (recomputed only when the evidence changed) and similarity groups."""
    from ..db import ReviewAssessment, ReviewSimilarityGroup
    from ..migrations import evidence_hash
    from .credibility import CONFIG
    for r, v in pairs:
        if r.id is None:
            continue
        h = evidence_hash(r.text, r.rating, r.verified, r.review_date, CONFIG["version"], v["group"] and v["group"]["size"])
        row = db.get(ReviewAssessment, r.id)
        if row is None:
            db.add(ReviewAssessment(review_id=r.id, label=v["label"], score=v["score"], signals=v["signals"],
                                    similarity_group=v["group"] and v["group"]["id"], evidence_hash=h))
        elif row.evidence_hash != h:
            row.label, row.score, row.signals, row.evidence_hash = v["label"], v["score"], v["signals"], h
    db.query(ReviewSimilarityGroup).filter(ReviewSimilarityGroup.variant_id == product.id).delete()
    for g in groups_out:
        db.add(ReviewSimilarityGroup(variant_id=product.id, kind=g["kind"], review_ids=g["review_ids"],
                                     platforms=g["platforms"], similarity=g["similarity"], assessment=g["assessment"]))
    db.commit()


def analyse_product(product: Product, store_name=lambda s: s, use_ai: bool = True, db=None) -> dict:
    crit_words = sorted({w for c in criteria_for(product.category) for w in c["words"]})
    product_text = " ".join([product.title] + [str(v.get("value", "")) for v in (product.specs or {}).values()
                                               if isinstance(v, dict)])
    all_reviews = [r for l in product.listings for r in l.reviews]
    # classify all platforms together, so copied wording ACROSS stores is detected too
    verdicts = credibility.classify(all_reviews, crit_words, product_text) if all_reviews else []
    everything = list(zip(all_reviews, verdicts))
    by_listing = {}
    for r, v in everything:
        by_listing.setdefault(r.listing_id, []).append((r, v))

    stores = []
    for l in product.listings:
        pairs = by_listing.get(l.id, [])
        name = store_name(l.store)
        sigs = review_signals(l.reviews)
        dist = credibility.rating_distribution_signal(l.reviews)
        if dist and not any(s["type"] == "polarised" for s in sigs):
            sigs.append({"type": "distribution", "text": dist})
        activity = credibility.activity_analysis(l.reviews)
        counts = {k: sum(v["label"] == k for _, v in pairs) for k in ("genuine", "suspicious", "uncertain")}
        credible = [(r, v) for r, v in pairs if v["label"] != "suspicious"]
        if pairs:
            availability = None
        elif l.rating_count:
            availability = (f"Review data unavailable from this source: {name} shows {l.rating_count} ratings, "
                            f"but their text isn't available on the page CartWise read.")
        else:
            availability = "Review data unavailable from this source."
        act = {k: v for k, v in activity.items() if k != "bursts"}
        act["bursts"] = [{k: b[k] for k in b if k != "members"} for b in activity["bursts"]]
        stores.append({"listing_id": l.id, "store": l.store, "store_name": name, "url": l.url,
                       "review_count": len(pairs), "store_rating": l.rating, "store_rating_count": l.rating_count,
                       "availability": availability, "credibility": counts, "signals": sigs, "activity": act,
                       "positive": [review_dict(r, name, v) for r, v in _top(credible, True)],
                       "negative": [review_dict(r, name, v) for r, v in _top(credible, False)],
                       "themes": themes(criterion_scores([r for r, _ in credible], product.category))})

    credible = [(r, v) for r, v in everything if v["label"] != "suspicious"]
    positive, negative = _top(credible, True), _top(credible, False)
    groups = {}
    for k in ("genuine", "suspicious", "uncertain"):
        chosen = sorted([(r, v) for r, v in everything if v["label"] == k], key=lambda pv: -pv[1]["usefulness"])[:40]
        groups[k] = [review_dict(r, store_name(r.listing.store), v) for r, v in chosen]
    counts = {k: sum(v["label"] == k for _, v in everything) for k in ("genuine", "suspicious", "uncertain")}
    # similarity groups with their members, so the UI can show "similar to N other reviews"
    sim_groups, seen = [], set()
    for r, v in everything:
        g = v["group"]
        if g and g["id"] not in seen:
            seen.add(g["id"])
            members = [(rr, vv) for rr, vv in everything if vv["group"] and vv["group"]["id"] == g["id"]]
            sim_groups.append({"kind": g["kind"], "platforms": g["platforms"], "similarity": g["similarity"],
                               "assessment": g["assessment"], "size": len(members),
                               "review_ids": [rr.id for rr, _ in members],
                               "examples": [{"store_name": store_name(rr.listing.store), "date": rr.review_date,
                                             "text": rr.text[:200]} for rr, _ in members[:3]]})

    aspects = criterion_scores([r for r, _ in credible], product.category)
    summary = None
    if use_ai and len(credible) >= MIN_FOR_ANALYSIS:
        summary = llm.summarise_reviews([r.text for r, _ in positive + credible[:6]][:10], [r.text for r, _ in negative][:8])
    if summary:
        summary.update(source="ai", based_on=len(credible))
    else:
        summary = fallback_summary(aspects, len(credible)) | {"source": "rules"}
    if db is not None and everything:
        _persist(db, product, everything, sim_groups)

    total = len(everything)
    note = None
    if total == 0:
        note = "No review text was available on the pages CartWise has read for this product."
    elif total < MIN_FOR_ANALYSIS:
        note = f"Only {total} review(s) available: too few for a reliable analysis."
    unavailable = everything[0][1]["unavailable_signals"] if everything else []
    return {
        "product_id": product.id, "total": total, "counts": counts, "note": note,
        "summary": summary, "aspects": aspects, "stores": stores, "groups": groups, "similarity_groups": sim_groups,
        "positive": [review_dict(r, store_name(r.listing.store), v) for r, v in positive],
        "negative": [review_dict(r, store_name(r.listing.store), v) for r, v in negative],
        "unavailable_signals": unavailable,
        "suspicious_share": round(counts["suspicious"] / total, 3) if total else 0.0,
        "disclaimer": "Credibility labels are signals to weigh, not proof that a review is fake.",
    }
