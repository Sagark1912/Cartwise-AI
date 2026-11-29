"""Review credibility: Likely genuine / Suspicious / Uncertain, with inspectable signals.

Principles
  * Signals, not verdicts of fraud. A review is never called fake; "Suspicious" means several
    independent indicators associated with manipulation were found.
  * No single signal decides. Being short, positive or negative is never enough on its own:
    "Suspicious" needs a low score AND at least two different kinds of warning sign.
  * Verified purchase is a positive signal, not proof.
  * Missing data (e.g. reviewer history) is reported as unavailable, never guessed.
  * Thresholds and weights live in app/credibility_config.json.

Every signal is returned as {"signal", "effect", "explanation"} so the UI can show exactly why.
"""
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

from rapidfuzz import fuzz
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

from .textnorm import exact_hash, normalise, normalised_hash

_vader = SentimentIntensityAnalyzer()
CONFIG = json.loads((Path(__file__).resolve().parent.parent / "credibility_config.json").read_text(encoding="utf-8"))
W = CONFIG["weights"]

PROMO = re.compile(
    r"must ?buy|best (product|purchase|phone|laptop|headphones?|earbuds?) ever|go for it|"
    r"100\s*%|don'?t think twice|buy (it )?now|worth (every|each) (penny|rupee)|blindly buy|"
    r"super ?b? product,? must|5 stars? (all the way|for sure)", re.I)
TIME_OF_USE = re.compile(
    r"\b(after|for|since|using (it )?for|used (it )?for|over)\s+(\d+|a|one|two|three|four|six|few|several)\s+"
    r"(day|days|week|weeks|month|months|year|years)\b", re.I)
CONTRAST = re.compile(r"\b(but|however|although|though|only issue|only problem|downside|cons?:|except|on the other hand)\b", re.I)
NUMBER_DETAIL = re.compile(r"\b\d+(\.\d+)?\s*(hours?|hrs?|%|mah|gb|fps|db|minutes?|mins?|days?|w|kg|°c|m)\b", re.I)


GENERIC_WORDS = {"is", "are", "was", "the", "a", "an", "and", "very", "so", "too", "good", "great", "nice", "excellent",
                 "awesome", "bad", "poor", "ok", "okay", "average", "best", "worst", "quality", "life", "product",
                 "it", "its", "this", "for", "of", "with", "but", "not", "really", "also", "overall", "price", "value",
                 "money", "sound", "fine", "decent", "superb", "amazing", "love", "loved"}


def _words(t: str) -> int:
    return len(re.findall(r"\w+", t or ""))


def _sent(t: str) -> float:
    return _vader.polarity_scores(t or "")["compound"]


# ---------------------------------------------------------------- near-duplicate detection (MinHash)
NUM_HASHES = 64


def _shingles(text: str, k: int = 3) -> set[str]:
    w = normalise(text).split()
    if len(w) < k:
        return {" ".join(w)} if w else set()
    return {" ".join(w[i:i + k]) for i in range(len(w) - k + 1)}


def _minhash(sh: set[str]) -> list[int]:
    if not sh:
        return [0] * NUM_HASHES
    out = []
    for seed in range(NUM_HASHES):
        out.append(min(int.from_bytes(hashlib.blake2b(f"{seed}|{s}".encode(), digest_size=8).digest(), "big") for s in sh))
    return out


def _jaccard_est(a: list[int], b: list[int]) -> float:
    return sum(x == y for x, y in zip(a, b)) / NUM_HASHES


def similarity_groups(reviews: list, product_text: str = "", product_terms: set[str] | None = None) -> list[dict]:
    """Groups of identical / near-identical reviews. Each group: {kind, members, platforms, similarity, assessment}."""
    n = len(reviews)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        parent[find(i)] = find(j)

    kind_of: dict[tuple[int, int], tuple[str, float]] = {}
    exact = defaultdict(list)
    normd = defaultdict(list)
    for i, r in enumerate(reviews):
        if _words(r.text) >= 2:
            exact[exact_hash(r.text)].append(i)
            normd[normalised_hash(r.text)].append(i)
    for idx in exact.values():
        for j in idx[1:]:
            union(idx[0], j)
            kind_of[(idx[0], j)] = ("exact", 1.0)
    for idx in normd.values():
        for j in idx[1:]:
            if find(idx[0]) != find(j):
                union(idx[0], j)
                kind_of[(idx[0], j)] = ("normalised", 1.0)
    sigs = [(_minhash(_shingles(r.text)) if _words(r.text) >= CONFIG["near_duplicate_min_words"] else None) for r in reviews]
    for i in range(n):
        if sigs[i] is None:
            continue
        for j in range(i + 1, n):
            if sigs[j] is None or find(i) == find(j):
                continue
            est = _jaccard_est(sigs[i], sigs[j])
            if est >= CONFIG["near_duplicate_jaccard"]:
                ratio = fuzz.ratio(normalise(reviews[i].text), normalise(reviews[j].text)) / 100
                if ratio >= 0.75:   # confirm the MinHash estimate on the actual text
                    union(i, j)
                    kind_of[(i, j)] = ("near", round(max(est, ratio), 2))
        # short reviews: near-identical wording via edit distance only
    for i in range(n):
        if sigs[i] is not None or _words(reviews[i].text) < 3:
            continue
        for j in range(i + 1, n):
            if sigs[j] is None and _words(reviews[j].text) >= 3 and find(i) != find(j):
                ratio = fuzz.ratio(normalise(reviews[i].text), normalise(reviews[j].text)) / 100
                if ratio >= 0.88:
                    union(i, j)
                    kind_of[(i, j)] = ("near", round(ratio, 2))
    groups = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(i)
    out = []
    prod_norm = normalise(product_text)
    terms = product_terms or set()
    for members in groups.values():
        if len(members) < 2:
            continue
        kinds = [v for (a, b), v in kind_of.items() if a in members and b in members]
        kind = "exact" if any(k == "exact" for k, _ in kinds) else ("normalised" if any(k == "normalised" for k, _ in kinds) else "near")
        sim = max((s for _, s in kinds), default=1.0)
        sample = normalise(reviews[members[0]].text)
        words = sample.split()
        # what kind of similarity is this?
        if prod_norm and len(sample) > 30 and (sample in prod_norm or fuzz.partial_ratio(sample, prod_norm) >= 90):
            assessment = "product_description"
        elif words and len(words) <= 10 and sum(w in terms or w in GENERIC_WORDS for w in words) / len(words) >= 0.8:
            # short phrases built from product terms and everyday words ("noise cancellation is good")
            # naturally look alike across buyers: that's shared terminology, not copying
            assessment = "shared_terminology"
        else:
            assessment = "copied_wording"
        platforms = sorted({r.listing.store for r in (reviews[m] for m in members) if getattr(r, "listing", None)})
        out.append({"kind": kind, "members": members, "platforms": platforms, "similarity": sim, "assessment": assessment})
    return out


# ---------------------------------------------------------------- activity over time
def _in_sale(d: date) -> str | None:
    md = d.strftime("%m-%d")
    for s in CONFIG["sale_periods"]:
        if s["from"] <= md <= s["to"]:
            return s["name"]
    return None


def activity_analysis(reviews: list) -> dict:
    """Bursts and rating spikes, with context (launch period, sale events, sample size)."""
    dated = sorted((date.fromisoformat(r.review_date), i) for i, r in enumerate(reviews) if r.review_date)
    result = {"dated_reviews": len(dated), "bursts": [], "per_week": {}, "notes": []}
    if len(dated) < CONFIG["burst_min_dated_reviews"]:
        result["notes"].append(f"Only {len(dated)} dated reviews: too few to judge review timing.")
        return result
    weeks = Counter(d.isocalendar()[:2] for d, _ in dated)
    result["per_week"] = {f"{y}-W{w:02d}": c for (y, w), c in sorted(weeks.items())}
    first_day = dated[0][0]
    win = CONFIG["burst_window_days"]
    i = 0
    used = set()
    for a in range(len(dated)):
        if dated[a][1] in used:
            continue
        b = a
        while b < len(dated) and (dated[b][0] - dated[a][0]).days < win:
            b += 1
        members = [idx for _, idx in dated[a:b]]
        if len(members) >= max(CONFIG["burst_min_reviews"], CONFIG["burst_min_share"] * len(dated)):
            ratings = [reviews[m].rating for m in members if reviews[m].rating]
            overall = [r.rating for r in reviews if r.rating]
            spike = (sum(x == 5 for x in ratings) / len(ratings) if ratings else 0) - (sum(x == 5 for x in overall) / len(overall) if overall else 0)
            context = []
            if (dated[a][0] - first_day).days <= CONFIG["launch_window_days"]:
                context.append("close to when reviews for this product started (launch period)")
            sale = _in_sale(dated[a][0])
            if sale:
                context.append(f"during {sale}, when many people buy")
            result["bursts"].append({"start": dated[a][0].isoformat(), "end": dated[b - 1][0].isoformat(),
                                     "count": len(members), "members": members,
                                     "five_star_spike": round(spike, 2), "context": context})
            used.update(members)
    return result


# ---------------------------------------------------------------- per-review classification
def _sig(name: str, explanation: str, weight_key: str | None = None) -> dict:
    return {"signal": name, "effect": W.get(weight_key or name, 0), "explanation": explanation}


def classify(reviews: list, aspect_words: list[str] | None = None, product_text: str = "") -> list[dict]:
    """`reviews`: objects with rating, text, review_date, helpful, author, verified, reviewer_reviews, listing.
    Returns one dict per review (same order): label, score, signals, reasons, usefulness, group."""
    aspect_words = aspect_words or []
    n = len(reviews)
    terms = set(normalise(product_text).split()) | set(aspect_words)
    groups = similarity_groups(reviews, product_text, terms)
    group_of: dict[int, dict] = {}
    for gi, g in enumerate(groups):
        for m in g["members"]:
            group_of[m] = {**g, "id": gi}
    activity = activity_analysis(reviews)
    burst_of = {m: b for b in activity["bursts"] for m in b["members"]}
    verified_known = any(r.verified is not None for r in reviews)
    history_known = any(r.reviewer_reviews is not None for r in reviews)

    out = []
    for i, r in enumerate(reviews):
        t = r.text or ""
        low = t.lower()
        words = _words(t)
        sigs: list[dict] = []
        # ---- credibility signals
        if r.verified is True:
            sigs.append(_sig("verified_purchase", "Marked as a verified purchase on the store page (a positive sign, not proof)."))
        elif r.verified is False and verified_known:
            sigs.append(_sig("not_verified_where_others_are", "Not marked as a verified purchase, while other reviews on the page are."))
        aspects = sorted({w for w in aspect_words if re.search(rf"\b{re.escape(w)}\b", low)})
        if len(aspects) >= 2 or NUMBER_DETAIL.search(t):
            what = ", ".join(aspects[:3]) or "measured numbers"
            sigs.append(_sig("specific_details", f"Describes specific product details ({what})."))
        if TIME_OF_USE.search(t):
            sigs.append(_sig("time_of_use", "Reports experience over a period of use."))
        if CONTRAST.search(t) and words >= 12:
            sigs.append(_sig("balanced", "Balanced: mentions both good and bad points."))
        if words >= 40:
            sigs.append(_sig("detailed", f"Detailed ({words} words)."))
        if r.reviewer_reviews is not None and r.reviewer_reviews >= 5:
            sigs.append(_sig("reviewer_history", f"Reviewer has written {r.reviewer_reviews} reviews."))
        if (r.helpful or 0) >= 10:
            sigs.append(_sig("helpful_votes", f"{r.helpful} shoppers marked it helpful."))
        # ---- warning signals
        g = group_of.get(i)
        if g and g["assessment"] == "copied_wording":
            others = len(g["members"]) - 1
            if g["kind"] in ("exact", "normalised"):
                sigs.append(_sig("exact_duplicate", f"Identical wording to {others} other review(s)."))
            else:
                sigs.append(_sig("near_duplicate", f"Nearly identical wording to {others} other review(s) (similarity {g['similarity']:.2f})."))
            if len(g["platforms"]) > 1:
                sigs.append(_sig("cross_platform_copy", "The same wording appears on " + " and ".join(g["platforms"])
                                 + " (could also be the brand syndicating reviews)."))
        if PROMO.search(t) and words < 15 and not aspects:
            sigs.append(_sig("promotional_no_detail", "Promotional phrasing with no real-world detail."))
        b = burst_of.get(i)
        if b and words < 12:
            ctx = ("; " + "; ".join(b["context"])) if b["context"] else ""
            sig = _sig("burst_short", f"Posted during a burst of {b['count']} reviews in {CONFIG['burst_window_days']} days, with little detail{ctx}.")
            if b["context"]:
                sig["effect"] = round(sig["effect"] / 2, 2)   # launch/sale bursts are common and less telling
            sigs.append(sig)
        s = _sent(t)
        if r.rating is not None and words >= 5 and ((r.rating >= 4 and s < -0.5) or (r.rating <= 2 and s > 0.6)):
            sigs.append(_sig("rating_text_mismatch", "The star rating contradicts what the text says."))
        if re.search(r"(!{3,})|([A-Z]{6,}\s+[A-Z]{4,})", t):
            sigs.append(_sig("excessive_caps_or_exclamation", "Excessive capitals or exclamation marks."))

        score = sum(x["effect"] for x in sigs)
        negatives = {x["signal"] for x in sigs if x["effect"] < 0}
        if score <= CONFIG["suspicious_max_score"] and len(negatives) >= CONFIG["suspicious_min_distinct_negative_signals"]:
            label = "suspicious"
        elif score >= CONFIG["genuine_min_score"] and not (negatives & {"exact_duplicate", "near_duplicate"}):
            label = "genuine"
        else:
            label = "uncertain"
        ordered = sorted(sigs, key=lambda x: x["effect"], reverse=(label != "suspicious"))
        reasons = [x["explanation"] for x in ordered]
        if label == "uncertain" and not reasons:
            reasons = ["Not enough evidence either way (e.g. a short review with no verified-purchase information). "
                       "Short reviews are not treated as suspicious on their own."]
        usefulness = (r.helpful or 0) + min(words, 120) / 10 + 3 * len(aspects) + (3 if TIME_OF_USE.search(t) else 0)
        out.append({"label": label, "score": round(score, 2), "signals": sigs, "reasons": reasons,
                    "usefulness": round(usefulness, 1),
                    "group": ({"id": g["id"], "size": len(g["members"]), "kind": g["kind"], "platforms": g["platforms"],
                               "similarity": g["similarity"], "assessment": g["assessment"]} if g else None)})

    not_available = []
    if not verified_known:
        not_available.append("Verified-purchase status (not shown on the pages read)")
    if not history_known:
        not_available.append("Reviewer history (not shown on the pages read)")
    for o in out:
        o["unavailable_signals"] = not_available
    return out


def rating_distribution_signal(reviews: list) -> str | None:
    counts = Counter(r.rating for r in reviews if r.rating)
    total = sum(counts.values())
    if total >= 10 and (counts[5] + counts[1]) / total > 0.85 and counts[1] >= 2 and counts[3] + counts[4] <= 0.1 * total:
        return "Unusual rating distribution: almost all reviews are 5★ or 1★ with very few in between."
    return None
