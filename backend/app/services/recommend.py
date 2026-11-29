"""Purpose-aware recommendation engine (evidence-based).

1. Answers -> importance weights per criterion, hard requirements and a budget.
2. Every known variant in the category is judged per criterion from evidence only: specs stated on
   store pages (rule-scored) and credible reviews (suspicious ones left out). No evidence = unknown,
   never a made-up score.
3. Ranking = fit to the buyer + review trustworthiness + price, computed in code. Verdicts:
   Best overall, Best budget option, Best alternative, Not recommended. A product failing a hard
   requirement can't be Best overall while another product meets it.
4. For the chosen variant, the best place to buy weighs price, shipping, seller, stock, delivery,
   warranty and returns (not just the lowest price).
5. Every reason cites evidence ids (see evidence.py). The AI only explains these results; its output
   is validated against the evidence (ai_guard.py) and replaced by rule-based text if it fails.
"""
import hashlib
import json
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import AICache, Listing, Product
from . import ai_guard, llm, prices
from .criteria import criteria_for, spec_scores
from .evidence import Evidence, register_listing, register_specs
from .questionnaire import questions_for
from .reviews import analyse_product
from .signals import review_signals
from .sources import same_world, search_links, store_name

UNKNOWN = 0.45          # used for ranking when there is no evidence (slightly below neutral), never shown as a score
BASE_WEIGHT = 0.4       # every criterion counts a little; the buyer's answers decide what counts a lot
MAX_CANDIDATES = 40
SCORE_NOTE = ("Fit scores are CartWise's relative judgement from the evidence collected (specs stated on store pages "
              "and credible reviews), weighted by your answers. They are not lab measurements.")


def words(score: float | None) -> str:
    if score is None:
        return "unknown"
    return "strong" if score >= 0.7 else "good" if score >= 0.58 else "average" if score > 0.45 else "weak"


def parse_answers(questions: list[dict], answers: dict) -> tuple[dict, dict, float | None, list[dict]]:
    weights: dict[str, float] = {}
    require: dict[str, float] = {}
    budget, readable = None, []
    for q in questions:
        given = answers.get(q["id"])
        if given in (None, "", [], "__skip__"):
            continue
        chosen = given if isinstance(given, list) else [given]
        for o in q["options"]:
            if o["label"] in chosen:
                for k, w in o.get("weights", {}).items():
                    weights[k] = weights.get(k, 0) + w
                for k, m in (o.get("require") or {}).items():
                    require[k] = max(require.get(k, 0), m)
                if q["id"] == "budget":
                    budget = o.get("max_price")
                    if budget is None:
                        m = re.search(r"₹\s*([\d,]+)", o["label"])
                        budget = float(m.group(1).replace(",", "")) if m else None
        readable.append({"question": q["text"], "answer": ", ".join(chosen)})
    extra = answers.get("_notes")
    if isinstance(extra, str) and extra.strip():
        readable.append({"question": "Anything else", "answer": extra.strip()[:300]})
    return weights, require, budget, readable


# ---------------------------------------------------------------- per-variant evaluation
def evaluate_product(p: Product, category: str, weights: dict, require: dict, db=None, ev: Evidence | None = None) -> dict | None:
    ev = ev or Evidence()
    offers = [l for l in p.listings if l.price is not None and l.match_confidence != "uncertain"]
    if not offers:
        return None
    buyable = [l for l in offers if l.availability != "out_of_stock"] or offers
    listing_ev = {l.id: register_listing(ev, l, store_name(l.store)) for l in offers}
    spec_ids = register_specs(ev, p, store_name)

    def store_cost(l):
        # Price matters most, but a low-rated seller or a listing with manipulated-looking reviews
        # makes a slightly cheaper offer less attractive.
        penalty = (1 if (l.seller_rating is not None and l.seller_rating < 4) else 0) + \
                  (1 if len(review_signals(l.reviews)) >= 2 else 0)
        return prices.total_cost(l) * (1 + 0.15 * penalty)
    best = min(buyable, key=store_cost)
    rv = analyse_product(p, store_name, use_ai=False)
    review_stores = ", ".join(sorted({s["store_name"] for s in rv["stores"] if s["review_count"]})) or "no store"
    rev_id = ev.add(f"reviews:{p.id}", "reviews", "review credibility",
                    {"total": rv["total"], **rv["counts"]}, f"Reviews read on {review_stores}",
                    status="verified" if rv["total"] else "unavailable",
                    quality="suspicious reviews are excluded from scores")
    all_titles = " | ".join(l.title for l in p.listings)
    specs = spec_scores(category, p.specs or {}, all_titles)
    crit_eval, known_w, fit_num, fit_den = {}, 0.0, 0.0, 0.0
    for c in criteria_for(category):
        k = c["key"]
        evidence, vals = [], []
        if k in specs:
            sid = ev.add(f"crit:{p.id}:{k}:spec", "spec_judgement", c["label"], specs[k][1],
                         "specs/title stated on store pages",
                         status="verified" if p.specs else "unverified",
                         quality="rule-based reading of stated specs" if p.specs else "read from the listing title only")
            vals.append(specs[k][0])
            evidence.append({"kind": "spec", "text": specs[k][1], "id": sid})
        a = rv["aspects"].get(k) or {}
        if a.get("score") is not None and a.get("mentions", 0) >= 2:
            tone = "mostly positive" if a["score"] >= 0.58 else "mixed" if a["score"] > 0.45 else "mostly negative"
            text = f"{a['mentions']} mentions in credible reviews, {tone}"
            rid = ev.add(f"crit:{p.id}:{k}:reviews", "review_judgement", c["label"], text,
                         f"Credible reviews on {review_stores}", status="verified",
                         quality="sentiment of review sentences mentioning it")
            vals.append(a["score"])
            evidence.append({"kind": "reviews", "text": text, "id": rid})
        score = sum(vals) / len(vals) if vals else None
        w = max(BASE_WEIGHT + weights.get(k, 0), 0.0)
        fit_num += w * (score if score is not None else UNKNOWN)
        fit_den += w
        if score is not None:
            known_w += w
        else:
            ev.add(f"missing:{p.id}:{k}", "missing", c["label"], None, "CartWise", status="unavailable",
                   quality="no stated spec and no credible review mentions")
        crit_eval[k] = {"label": c["label"], "score": None if score is None else round(score, 3),
                        "verdict": words(score), "weight": round(w, 2), "evidence": evidence,
                        "evidence_ids": [x["id"] for x in evidence] or [f"missing:{p.id}:{k}"]}
    fit = fit_num / fit_den if fit_den else UNKNOWN
    failures = []
    for k, minimum in require.items():
        e = crit_eval.get(k)
        if e and e["score"] is not None and e["score"] < minimum:
            failures.append({"text": f"Doesn't meet your requirement for {e['label']} ({e['evidence'][0]['text'] if e['evidence'] else 'evidence is weak'}).",
                             "evidence_ids": e["evidence_ids"]})
        elif e and e["score"] is None:
            failures.append({"text": f"Couldn't confirm {e['label']}, which you said you need: no spec or review evidence.",
                             "evidence_ids": e["evidence_ids"]})
    seller = best.seller_rating
    trust = 1.0 - min(rv["suspicious_share"] * 1.5, 0.6)
    if seller is not None:
        trust = 0.7 * trust + 0.3 * max(0.0, min(1.0, (seller - 3) / 2))
    hist = prices.full_listing_history(best, db)
    hseries = next((s for s in hist.get("series", []) if s["coverage"]["level"] != "unavailable"), None)
    hist_id = ev.add(f"history:{best.id}", "history", "price history", {
        "verdict": hist["verdict"], "coverage": hist.get("coverage", {}).get("text"),
        **({k: hseries["stats"][k] for k in ("lowest", "highest", "average", "observations")} if hseries else {})},
        hseries["source_label"] if hseries else "CartWise", source_url=best.url, marketplace=best.store,
        collected_at=hseries.get("retrieved_at") if hseries else None,
        status="verified" if hseries else "unavailable", quality=hist.get("coverage", {}).get("text", ""))
    return {
        "product": p, "best_listing": best, "offers": offers, "total": prices.total_cost(best), "fit": round(fit, 4),
        "coverage": round(known_w / fit_den, 3) if fit_den else 0, "criteria": crit_eval,
        "failures": failures, "trust": round(trust, 3), "reviews": rv, "history": hist,
        "stores": sorted({l.store for l in offers}), "out_of_stock": all(l.availability == "out_of_stock" for l in offers),
        "ev": {"listing": listing_ev, "specs": spec_ids, "reviews": rev_id, "history": hist_id},
    }


def score_breakdown(e: dict) -> list[dict]:
    tot = sum(c["weight"] for c in e["criteria"].values()) or 1
    rows = []
    for k, c in sorted(e["criteria"].items(), key=lambda kv: -kv[1]["weight"]):
        rows.append({"criterion": c["label"], "weight_pct": round(100 * c["weight"] / tot, 1),
                     "assessment": c["verdict"], "score_pct": None if c["score"] is None else round(100 * c["score"]),
                     "contribution_pct": None if c["score"] is None else round(100 * c["weight"] * c["score"] / tot, 1),
                     "evidence_ids": c["evidence_ids"]})
    return rows


def summary(e: dict, budget: float | None) -> dict:
    p, l = e["product"], e["best_listing"]
    top = sorted(e["criteria"].values(), key=lambda c: -c["weight"])
    return {
        "product_id": p.id, "variant_id": p.id, "canonical_id": p.canonical_id, "title": p.title, "category": p.category,
        "attributes": p.attributes or {},
        "best_price": e["total"], "store": l.store, "store_name": store_name(l.store), "url": l.url,
        "match_confidence": l.match_confidence, "origin": l.origin, "discount_pct": prices.discount_pct(l),
        "availability": l.availability or "unknown", "seller": l.seller, "seller_rating": l.seller_rating, "rating": l.rating,
        "fit_pct": round(100 * e["fit"]), "evidence_coverage_pct": round(100 * e["coverage"]),
        "review_counts": e["reviews"]["counts"], "suspicious_share": e["reviews"]["suspicious_share"],
        "price_verdict": e["history"]["verdict"], "price_observations": e["history"]["observations"],
        "history_coverage": e["history"].get("coverage"),
        "within_budget": budget is None or e["total"] <= budget,
        "criteria": [dict(c, key=k) for k, c in sorted(e["criteria"].items(), key=lambda kv: -kv[1]["weight"])],
        "score_breakdown": score_breakdown(e), "score_note": SCORE_NOTE,
        "important_criteria": [c["label"] for c in top[:3]],
        "specs": {k: v["value"] for k, v in list((p.specs or {}).items())[:20]},
        "missing_information": missing_info(e),
    }


def missing_info(e: dict) -> list[str]:
    out = [f"No evidence on {c['label']}" for c in sorted(e["criteria"].values(), key=lambda c: -c["weight"])
           if c["score"] is None and c["weight"] >= 1.5]
    l = e["best_listing"]
    if l.delivery_fee is None:
        out.append(f"Shipping charge not shown on {store_name(l.store)}")
    if (e["history"].get("coverage") or {}).get("level") == "unavailable":
        out.append("Price history unavailable")
    if not e["reviews"]["total"]:
        out.append("No review text available")
    return out


def reasons_for(e: dict, kind: str, budget: float | None, cheapest: float) -> list[dict]:
    out = []
    important = sorted(e["criteria"].values(), key=lambda c: -c["weight"])[:4]
    for c in important:
        if c["score"] is not None and c["score"] >= 0.58:
            ev0 = c["evidence"][0]
            out.append({"kind": ev0["kind"], "text": f"{c['label'].capitalize()}: {c['verdict']}. {ev0['text']}.",
                        "evidence_ids": c["evidence_ids"]})
        elif c["score"] is not None and c["score"] <= 0.45:
            ev0 = c["evidence"][0]["text"] if c["evidence"] else ""
            out.append({"kind": "analysis", "text": f"Weak on {c['label']}, which matters to you. {ev0}".strip(),
                        "evidence_ids": c["evidence_ids"]})
        elif c["score"] is None and c["weight"] >= 2:
            out.append({"kind": "analysis", "text": f"No evidence yet on {c['label']}, one of your priorities.",
                        "evidence_ids": c["evidence_ids"]})
    total, l = e["total"], e["best_listing"]
    price_ids = [e["ev"]["listing"][l.id]["price"], e["ev"]["listing"][l.id]["shipping"]]
    if kind == "best_budget":
        out.insert(0, {"kind": "price", "text": f"₹{total:,.0f}, the best value among options within your budget.",
                       "evidence_ids": price_ids})
    elif total == cheapest:
        out.append({"kind": "price", "text": f"Lowest price among the products compared (₹{total:,.0f}).", "evidence_ids": price_ids})
    if budget is not None and total > budget:
        out.append({"kind": "price", "text": f"₹{total - budget:,.0f} over your budget of ₹{budget:,.0f}.", "evidence_ids": price_ids})
    out.append({"kind": "price", "text": e["history"]["verdict"], "evidence_ids": [e["ev"]["history"]]})
    rv = e["reviews"]
    if rv["total"]:
        c = rv["counts"]
        out.append({"kind": "reviews", "text": f"Review check: {c['genuine']} likely genuine, {c['uncertain']} uncertain, "
                                               f"{c['suspicious']} suspicious out of {rv['total']}.",
                    "evidence_ids": [e["ev"]["reviews"]]})
    for f in e["failures"]:
        out.append({"kind": "analysis", **f})
    return out


def not_recommended_reasons(e: dict, budget: float | None, best_fit: float) -> list[dict]:
    l = e["best_listing"]
    r = [{"kind": "analysis", **f} for f in e["failures"]]
    if budget is not None and e["total"] > budget:
        r.append({"kind": "price", "text": f"Costs ₹{e['total']:,.0f}, ₹{e['total'] - budget:,.0f} over your budget.",
                  "evidence_ids": [e["ev"]["listing"][l.id]["price"]]})
    if e["out_of_stock"]:
        r.append({"kind": "price", "text": "Out of stock on every store CartWise checked.",
                  "evidence_ids": [e["ev"]["listing"][x.id]["availability"] for x in e["offers"]]})
    weak = [c for c in sorted(e["criteria"].values(), key=lambda c: -c["weight"])[:3] if c["score"] is not None and c["score"] <= 0.45]
    for c in weak:
        r.append({"kind": "analysis", "text": f"Weak on {c['label']}, which you rated important.", "evidence_ids": c["evidence_ids"]})
    if e["reviews"]["suspicious_share"] >= 0.3:
        r.append({"kind": "reviews", "text": f"{round(100 * e['reviews']['suspicious_share'])}% of its reviews look suspicious.",
                  "evidence_ids": [e["ev"]["reviews"]]})
    return r


def compared_reasons(e: dict, best: dict) -> list[dict]:
    """Why a product that fails nothing still wasn't picked: where the best pick is stronger."""
    out = []
    for k, c in sorted(e["criteria"].items(), key=lambda kv: -kv[1]["weight"])[:4]:
        b = best["criteria"][k]
        if c["score"] is not None and b["score"] is not None and b["score"] - c["score"] >= 0.12:
            mine = c["evidence"][0]["text"] if c["evidence"] else c["verdict"]
            theirs = b["evidence"][0]["text"] if b["evidence"] else b["verdict"]
            out.append({"kind": "analysis", "text": f"Weaker than the best pick on {c['label']}: {mine} vs {theirs}.",
                        "evidence_ids": c["evidence_ids"] + b["evidence_ids"]})
        elif c["score"] is None and b["score"] is not None and c["weight"] >= 2:
            out.append({"kind": "analysis", "text": f"No evidence on {c['label']} (one of your priorities), while the best pick has some.",
                        "evidence_ids": c["evidence_ids"] + b["evidence_ids"]})
    l = e["best_listing"]
    if e["total"] > best["total"]:
        out.append({"kind": "price", "text": f"Costs ₹{e['total'] - best['total']:,.0f} more than the best pick.",
                    "evidence_ids": [e["ev"]["listing"][l.id]["price"], best["ev"]["listing"][best["best_listing"].id]["price"]]})
    return out[:3] or [{"kind": "analysis", "text": "A reasonable option, but slightly lower overall fit for your answers.",
                        "evidence_ids": [x for c in e["criteria"].values() for x in c["evidence_ids"]][:3]}]


def purchase_options(e: dict) -> list[dict]:
    """Where to buy THIS exact variant: price matters, but so do seller, stock, delivery, warranty, returns."""
    offers = e["offers"]
    if not offers:
        return []
    lo = min(prices.total_cost(l) for l in offers)
    rows = []
    for l in offers:
        ids = e["ev"]["listing"][l.id]
        total = prices.total_cost(l)
        score = 60 * (lo / total if total else 0)
        notes = []
        if l.availability == "out_of_stock":
            score -= 40; notes.append("Out of stock")
        elif l.availability == "in_stock":
            score += 6; notes.append("In stock")
        if l.seller_rating is not None:
            score += 8 * max(0, min(1, (l.seller_rating - 3) / 2))
            notes.append(f"Seller {l.seller} ({l.seller_rating}★)")
        elif l.seller:
            notes.append(f"Seller {l.seller} (rating not shown)")
        if l.delivery_fee is None:
            notes.append("Shipping charge not shown")
        if l.delivery_days is not None:
            score += 5 * max(0, 1 - (l.delivery_days - 1) / 7)
        if l.warranty:
            score += 3; notes.append(f"Warranty: {l.warranty}")
        if l.returns_policy:
            score += 3; notes.append(f"Returns: {l.returns_policy}")
        if l.match_confidence == "probable":
            score -= 5; notes.append("Probable match (not every variant detail confirmed on this page)")
        if (l.origin or "page") in ("web", "search"):
            score -= 4; notes.append("Price from a " + ("web search" if l.origin == "web" else "search results page") + ": check on the store")
        offers_shown = [o["text"] for o in (l.offers or [])][:3]
        rows.append({"listing_id": l.id, "store": l.store, "store_name": store_name(l.store), "url": l.url,
                     "listed_price": l.price, "shipping": l.delivery_fee, "comparison_total": total,
                     "final_price": prices.final_price(l), "conditional_offers": offers_shown,
                     "availability": l.availability or "unknown", "match_confidence": l.match_confidence,
                     "score": round(score, 1), "notes": notes,
                     "evidence_ids": [ids[k] for k in ("price", "shipping", "seller", "availability", "warranty", "returns_policy") if k in ids]})
    rows.sort(key=lambda r: -r["score"])
    rows[0]["recommended"] = True
    if rows[0]["comparison_total"] != lo:
        rows[0]["why"] = ("Recommended over the cheapest listing because of " +
                          ", ".join(n for n in rows[0]["notes"] if not n.startswith("Shipping")) + ".")
    else:
        rows[0]["why"] = "Lowest price, with no stronger concerns about seller, stock or delivery than the alternatives."
    return rows


def trade_offs(best: dict, other: dict | None) -> list[dict]:
    if not other:
        return []
    out = []
    diff = (other["total"] or 0) - (best["total"] or 0)
    better = [c for k, c in best["criteria"].items() if c["score"] is not None and other["criteria"][k]["score"] is not None
              and other["criteria"][k]["score"] - c["score"] >= 0.1]
    worse = [c for k, c in best["criteria"].items() if c["score"] is not None and other["criteria"][k]["score"] is not None
             and c["score"] - other["criteria"][k]["score"] >= 0.1]
    name = other["product"].title
    pid_other = other["ev"]["listing"][other["best_listing"].id]["price"]
    pid_best = best["ev"]["listing"][best["best_listing"].id]["price"]
    if diff < 0 and better:
        out.append({"text": f"{name} costs ₹{-diff:,.0f} less and is stronger on " + ", ".join(c["label"] for c in better[:2]) + ".",
                    "evidence_ids": [pid_other, pid_best] + [i for c in better[:2] for i in c["evidence_ids"]][:4]})
    elif diff < 0:
        out.append({"text": f"You pay ₹{-diff:,.0f} more than {name} for " + (", ".join(c["label"] for c in worse[:2]) or "a better overall fit") + ".",
                    "evidence_ids": [pid_other, pid_best] + [i for c in worse[:2] for i in c["evidence_ids"]][:4]})
    elif better:
        out.append({"text": f"{name} is stronger on " + ", ".join(c["label"] for c in better[:2]) + f" but costs ₹{diff:,.0f} more.",
                    "evidence_ids": [pid_other, pid_best] + [i for c in better[:2] for i in c["evidence_ids"]][:4]})
    return out


def supporting_reviews(e: dict, ev: Evidence) -> list[dict]:
    """Credible reviews that mention the buyer's most important criteria."""
    top = sorted(e["criteria"].items(), key=lambda kv: -kv[1]["weight"])[:3]
    crit_words = {k: next((c["words"] for c in criteria_for(e["product"].category) if c["key"] == k), []) for k, _ in top}
    out = []
    for r in e["reviews"]["positive"] + e["reviews"]["negative"]:
        low = (r["text"] or "").lower()
        hits = [c["label"] for k, c in top if any(re.search(rf"\b{re.escape(w)}\b", low) for w in crit_words[k])]
        if hits and len(out) < 4:
            rid = ev.add(f"review:{r['id']}", "review", "review", r["text"][:300], r["store_name"],
                         source_url=r["source_url"], marketplace=r["store"], collected_at=r.get("date"),
                         status="verified", quality=f"{r.get('credibility', 'uncertain')} review, {r['rating']}★")
            out.append({"text": f"{r['store_name']} review ({r['rating']}★, {r.get('credibility')}): \"{r['text'][:140]}\"",
                        "about": hits, "evidence_ids": [rid]})
    return out


# ---------------------------------------------------------------- explanation
def rule_explanation(best: dict, alt: dict | None, budget_pick: dict | None, ev: Evidence) -> dict:
    crit = sorted(best["criteria"].values(), key=lambda c: -c["weight"])
    claim = lambda text, ids: {"text": text, "evidence_ids": ids}
    adv = [claim(f"{c['label'].capitalize()}: {c['evidence'][0]['text']}", c["evidence_ids"])
           for c in crit if c["score"] is not None and c["score"] >= 0.58 and c["evidence"]][:4]
    dis = [claim(f"{c['label'].capitalize()} is {c['verdict']}" + (f": {c['evidence'][0]['text']}" if c["evidence"] else ""), c["evidence_ids"])
           for c in crit if c["score"] is not None and c["score"] <= 0.45][:3]
    rv = best["reviews"]
    complaints = [claim(f"{r['store_name']}: \"{r['text'][:140]}\"",
                        [ev.add(f"review:{r['id']}", "review", "review", r["text"][:300], r["store_name"],
                                source_url=r["source_url"], marketplace=r["store"], collected_at=r.get("date"))])
                  for r in rv["negative"][:3]]
    known = [c for c in crit[:3] if c["score"] is not None]
    why = claim("It matches your priorities best among the products compared: "
                + (", ".join(f"{c['label']} ({c['verdict']})" for c in known) or "limited evidence available") + ".",
                [i for c in known for i in c["evidence_ids"]] or [best["ev"]["reviews"]])
    before = ["Confirm the final price, seller and return policy on the store page before paying."]
    if best["best_listing"].origin in ("web", "search"):
        before.append("This price wasn't read from the product page itself; check it on the store.")
    if rv["suspicious_share"] >= 0.2:
        before.append("Some reviews look suspicious; rely on the detailed, verified ones.")
    if best["coverage"] < 0.6:
        before.append("CartWise had limited spec/review evidence for this product; open more store pages to improve the analysis.")
    other = alt or budget_pick
    return {"best": {
        "why_suitable": why,
        "advantages": adv or [claim("No standout strengths confirmed by the evidence yet.", [best["ev"]["reviews"]])],
        "disadvantages": dis, "trade_offs": trade_offs(best, other),
        "recurring_complaints": complaints, "supporting_reviews": supporting_reviews(best, ev),
        "price_assessment": claim(best["history"]["verdict"], [best["ev"]["history"]]),
        "better_alternative": (claim(f"{alt['product'].title} is the next best fit for your answers; see the Best alternative card.",
                                     [i for c in alt["criteria"].values() for i in c["evidence_ids"]][:3]) if alt else None),
        "before_buying": before, "missing_information": missing_info(best),
        "data_quality": f"Evidence covers {round(100 * best['coverage'])}% of what you said matters.",
    }, "verdicts": [], "source": "rules"}


def ai_explanation(facts: dict, ev: Evidence, valid_products: dict[int, int], allow_numbers: set[float]) -> tuple[dict | None, str, list[str]]:
    """Ask the AI, validate against the evidence, retry once with the errors. Returns (explanation, status, errors)."""
    if not llm.enabled():
        return None, "ai_off", []
    evidence = {e["id"]: e for e in ev.as_list()}
    feedback, errors = None, []
    for attempt in range(2):
        raw = llm.evidence_explanation(facts, ev.as_list(set(facts["evidence_ids_in_scope"])), feedback)
        if raw is None:
            return None, "ai_unavailable", ["The AI service didn't answer"]
        exp, errors = ai_guard.validate(raw, evidence, valid_products, allow_numbers)
        if exp is not None and not errors:
            return exp.model_dump(), "ai_validated", []
        if exp is not None and attempt == 1:
            return exp.model_dump(), "ai_partially_rejected", errors
        feedback = errors[:10]
    return None, "ai_rejected", errors


def alternatives_to_research(db: Session, product: Product, answers_readable: list[dict], exclude: set[str]) -> list[dict]:
    key = hashlib.sha256(f"alt|{product.id}|{json.dumps(answers_readable, sort_keys=True)}".encode()).hexdigest()
    cached = db.get(AICache, key)
    if cached:
        data = cached.value
    else:
        data = llm.suggest_alternatives(product.title, product.category, {a["question"]: a["answer"] for a in answers_readable})
        if not data:
            return []
        db.add(AICache(key=key, kind="alternatives", value=data))
        db.commit()
    out = []
    for a in (data.get("alternatives") or [])[:4]:
        name = str(a.get("name", ""))[:100]
        if name:
            out.append({"name": name, "why": str(a.get("why", ""))[:200], "search_links": search_links(name, exclude=set())[:4],
                        "status": "AI suggestion: not researched yet (no prices, specs or reviews checked)"})
    return out


AI_STATUS_TEXT = {
    "ai_validated": "AI explanation checked against the evidence.",
    "ai_partially_rejected": "AI explanation checked; statements the evidence didn't support were removed.",
    "ai_rejected": "AI explanation failed the evidence check, so rule-based reasons are shown instead.",
    "ai_unavailable": "AI-generated analysis is temporarily unavailable; showing evidence-backed rule-based reasons.",
    "ai_off": "AI analysis is off (no AI key); showing evidence-backed rule-based reasons.",
}


def _similar_general(a: Product, b: Product) -> bool:
    """In 'general' category, only compare products of the same kind (avoid comparing a soldering iron to a sensor)."""
    if a.canonical_id and a.canonical_id == b.canonical_id:
        return True
    stop = {
        "with", "for", "and", "the", "kit", "set", "pro", "new", "pack", "pcs", "mini", "usb", "led", "black", "white",
        "electronic", "electronics", "hobby", "diy", "repair", "educational", "projects", "project", "professional",
        "adjustable", "digital", "tool", "tools", "home", "use", "high", "quality", "multi", "purpose",
    }
    toks = lambda s: [w for w in re.findall(r"[a-z0-9]{3,}", (s or "").lower()) if w not in stop]
    wa, wb = toks(a.title), toks(b.title)
    head_overlap = set(wa[:5]) & set(wb[:5])
    if len(head_overlap) >= 2 or len(set(wa) & set(wb)) >= 3:
        return True
    from rapidfuzz import fuzz
    return fuzz.token_set_ratio(" ".join(wa), " ".join(wb)) >= 55


def recommend(db: Session, product: Product, answers: dict) -> dict:
    category = product.category
    qset = questions_for(db, product)
    weights, require, budget, readable = parse_answers(qset["questions"], answers)
    ev = Evidence()

    products = db.scalars(select(Product).where(Product.category == category).order_by(Product.id.desc())).all()
    products = [product] + [
        p for p in products
        if p.id != product.id and same_world(p, product)
        and (category != "general" or _similar_general(product, p))
    ][:MAX_CANDIDATES - 1]
    evals = [e for e in (evaluate_product(p, category, weights, require, db, ev) for p in products) if e]
    if not evals:
        return {"error": "No prices found yet for this product or similar ones."}
    cheapest = min(e["total"] for e in evals)
    price_w = 0.15 if budget is not None else 0.07  # "No fixed limit" -> price matters less
    price_w = min(0.35, price_w + 0.05 * weights.get("_price", 0))  # "Value for money" / "Lowest price" answers
    for e in evals:
        price_score = (cheapest / e["total"]) ** 0.5 if e["total"] else 0
        e["overall"] = round((1 - 0.13 - price_w) * e["fit"] + 0.13 * e["trust"] + price_w * price_score, 4)
        if e["out_of_stock"]:
            e["overall"] *= 0.7
    ranked = sorted(evals, key=lambda e: -e["overall"])
    eligible = [e for e in ranked if (budget is None or e["total"] <= budget) and not e["failures"] and not e["out_of_stock"]]

    # The buyer's single biggest priority breaks near-ties.
    top_crit = max((k for k in weights if not k.startswith("_")), key=lambda k: weights[k], default=None)
    close_call = None
    if top_crit and len(eligible) >= 2:
        a = eligible[0]
        sa = a["criteria"].get(top_crit, {}).get("score")
        rivals = [b for b in eligible[1:] if abs(a["fit"] - b["fit"]) <= 0.03
                  and b["criteria"].get(top_crit, {}).get("score") is not None
                  and (sa is None or b["criteria"][top_crit]["score"] - sa >= 0.15)]
        if rivals:
            b = max(rivals, key=lambda e: e["criteria"][top_crit]["score"])
            eligible.remove(b)
            eligible.insert(0, b)
            close_call = (b, a, top_crit)
    best = eligible[0] if eligible else ranked[0]
    pool = [e for e in eligible if e is not best]
    cheaper = [e for e in pool if e["total"] < best["total"] and e["fit"] >= best["fit"] - 0.15]
    budget_pick = max(cheaper, key=lambda e: e["fit"] / (e["total"] / cheapest) ** 0.35) if cheaper else None
    rest = sorted([e for e in pool if e is not budget_pick and e["fit"] >= best["fit"] - 0.12], key=lambda e: -e["fit"])
    alt = rest[0] if rest else None
    chosen = {id(x) for x in (best, budget_pick, alt) if x}
    not_rec, also = [], []
    for e in ranked:
        if id(e) in chosen:
            continue
        reasons = not_recommended_reasons(e, budget, best["fit"])
        if reasons:
            not_rec.append((e, reasons))          # fails a requirement / budget / priority, or other red flags
        else:
            also.append((e, compared_reasons(e, best)))   # fine, just not the best fit

    def verdict(kind, e, reasons=None):
        return {"kind": kind, **summary(e, budget),
                "reasons": reasons if reasons is not None else reasons_for(e, kind, budget, cheapest)}

    verdicts = {"best_overall": verdict("best_overall", best),
                "best_budget": verdict("best_budget", budget_pick) if budget_pick else None,
                "best_alternative": verdict("best_alternative", alt) if alt else None,
                "not_recommended": [verdict("not_recommended", e, r) for e, r in not_rec[:5]],
                "also_considered": [verdict("also_considered", e, r) for e, r in also[:5]]}
    verdicts["best_overall"]["purchase_options"] = purchase_options(best)
    notes = []
    if not eligible:
        notes.append("No compared product meets all your requirements and budget; the best overall pick is the closest match.")
    if close_call:
        w_, l_, k_ = close_call
        notes.append(f"Close call: {w_['product'].title} and {l_['product'].title} fit you almost equally. "
                     f"You said {w_['criteria'][k_]['label']} matters most, and the evidence favours {w_['product'].title} on it.")
    else:
        near = [e for e in eligible[1:] if abs(e["fit"] - best["fit"]) <= 0.02]
        if near:
            notes.append(f"Close call: {near[0]['product'].title} fits you almost as well; compare the reasons below.")
    if len(evals) == 1:
        notes.append("Only this product has been researched so far, so there is nothing to compare it against yet. "
                     "Open similar products or a store search results page and CartWise will add them.")
    if best["coverage"] < 0.5:
        notes.append("Limited evidence: CartWise could confirm less than half of what you said matters for the best pick. "
                     "Treat this recommendation as provisional.")

    # ---- explanation: AI (validated) or rules
    rule_exp = rule_explanation(best, alt, budget_pick, ev)
    scope = {e["id"] for e in ev.as_list()}
    allow_numbers = {round(float(x), 2) for e in evals for x in (e["total"],) if x} | {round(budget, 2)} if budget else \
        {round(float(e["total"]), 2) for e in evals if e["total"]}
    for e in evals:
        if budget and e["total"] > budget:
            allow_numbers.add(round(e["total"] - budget, 2))
    for e in [x for x in (budget_pick, alt) if x]:
        allow_numbers.add(round(abs(e["total"] - best["total"]), 2))
    facts = {
        "buyer_answers": readable, "budget_inr": budget, "hard_requirements": list(require),
        "verdicts": [{"verdict": k, "product_id": v["product_id"], "variant_id": v["variant_id"], "title": v["title"],
                      "price_inr": v["best_price"], "store": v["store_name"], "fit_pct": v["fit_pct"],
                      "reasons": [{"text": r["text"], "evidence_ids": r.get("evidence_ids", [])} for r in v["reasons"]],
                      "missing_information": v["missing_information"]}
                     for k, v in [("best_overall", verdicts["best_overall"]), ("best_budget", verdicts["best_budget"]),
                                  ("best_alternative", verdicts["best_alternative"])] if v]
        + [{"verdict": "not_recommended", "product_id": v["product_id"], "variant_id": v["variant_id"], "title": v["title"],
            "price_inr": v["best_price"], "reasons": [{"text": r["text"], "evidence_ids": r.get("evidence_ids", [])} for r in v["reasons"]]}
           for v in verdicts["not_recommended"]],
        "trade_offs": rule_exp["best"]["trade_offs"],
        "evidence_ids_in_scope": sorted(scope),
        "products_compared": len(evals),
    }
    valid_products = {e["product"].id: e["product"].id for e in evals}
    ai, ai_status, ai_errors = ai_explanation(facts, ev, valid_products, allow_numbers)
    if ai:
        explanation = {**ai, "source": "ai"}
        # keep the computed lists the AI isn't allowed to invent, and fill any stripped required fields
        for k in ("why_suitable", "price_assessment", "missing_information"):
            if not explanation["best"].get(k):
                explanation["best"][k] = rule_exp["best"][k]
        if not explanation["best"].get("supporting_reviews"):
            explanation["best"]["supporting_reviews"] = rule_exp["best"]["supporting_reviews"]
        for v in explanation.get("verdicts", []):
            for key in ("best_budget", "best_alternative"):
                if verdicts[key] and verdicts[key]["product_id"] == v["product_id"]:
                    verdicts[key]["ai_note"] = v["summary"]
            for nr in verdicts["not_recommended"]:
                if nr["product_id"] == v["product_id"]:
                    nr["ai_note"] = v["summary"]
    else:
        explanation = rule_exp

    research_more = []
    if llm.enabled() and (len(evals) < 6 or not alt):
        research_more = alternatives_to_research(db, product, readable, exclude={product.title})
    used = set()
    for blk in [verdicts["best_overall"], verdicts["best_budget"], verdicts["best_alternative"], *verdicts["not_recommended"]]:
        if blk:
            for r in blk["reasons"]:
                used.update(r.get("evidence_ids", []))
            for row in blk.get("purchase_options", []):
                used.update(row["evidence_ids"])
            for row in blk.get("score_breakdown", []):
                used.update(row["evidence_ids"])

    def collect(o):
        if isinstance(o, dict):
            used.update(o.get("evidence_ids", []) or [])
            for v in o.values():
                collect(v)
        elif isinstance(o, list):
            for v in o:
                collect(v)
    collect(explanation)
    return {
        "category": category, "question_source": qset["source"], "answers": readable, "budget": budget,
        "requirements": {k: v for k, v in require.items()}, "products_compared": len(evals),
        "verdicts": verdicts, "explanation": explanation, "notes": notes,
        "ai_status": ai_status, "ai_status_text": AI_STATUS_TEXT.get(ai_status, ""), "ai_validation_errors": ai_errors[:10],
        "evidence": ev.as_list(used), "score_note": SCORE_NOTE,
        "research_more": research_more, "viewed_product_id": product.id,
    }
