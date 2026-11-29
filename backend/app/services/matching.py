"""Finding the exact same product VARIANT across stores.

Multi-stage pipeline (see match_variant):
  1. identifiers  GTIN/EAN/UPC, MPN/model number, retailer IDs
  2. attributes   RAM, storage, CPU, GPU, screen, capacity, colour, size... (structured)
  3. title        normalised fuzzy similarity, supporting evidence only
  4. conflicts    any disagreement on a variant attribute or identifier rejects the candidate,
                  however similar the titles are
Outcome: exact | probable | uncertain (uncertain never joins the comparison) | none.
Missing information stays unknown; it is never assumed to match.
"""
import re

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..db import Product, ProductIdentifier
from .attributes import attributes_from, compare

SAME = float(__import__("os").getenv("MATCH_TITLE_PROBABLE", "0.82"))   # title similarity for a probable match
MAYBE = float(__import__("os").getenv("MATCH_TITLE_UNCERTAIN", "0.68"))  # below this: not the same product

STOPWORDS = {"with", "and", "the", "for", "new", "latest", "wireless", "bluetooth", "black", "white",
             "blue", "red", "grey", "gray", "colour", "color", "edition", "version", "-", "|",
             "original", "combo", "india", "online", "best", "playtime", "playback", "calling",
             "noise", "cancelling", "cancellation", "over", "ear", "true", "tws", "headset",
             "headphones", "earphones", "earbuds", "hours", "hrs"}
MODEL_RE = re.compile(r"\b([a-z]{1,8}[- ]?\d{1,5}[a-z0-9]*)\b", re.I)

CATEGORIES = {
    "headphones": ["headphone", "headphones", "headset", "earbud", "earbuds", "earphone", "earphones", "tws"],
    "laptops": ["laptop", "notebook", "macbook", "chromebook"],
    "phones": ["smartphone", "mobile phone", "iphone", "5g phone"],
}


def norm_model(model: str | None) -> str | None:
    if not model:
        return None
    # Regional / colour suffixes after a slash ("WH1000XM5/LMIN") are not part of the model number
    model = model.split("/")[0]
    parts = [p for p in re.split(r"[\s\-_/]+", model.lower()) if p]
    # Some shops put a URL slug or a full name in the model field ("boat-rockerz-plus-450-anc").
    # That isn't a model number, so ignore it rather than let it block a match.
    if len(parts) >= 3 and sum(p.isalpha() for p in parts) >= 2:
        return None
    m = re.sub(r"[^a-z0-9]", "", model.lower())
    return m if m and len(m) <= 20 else None


def model_relation(a: str | None, b: str | None) -> str:
    """How two normalised model numbers relate: same | near | different | unknown.

    'near' means they differ by one character in a way that could be a store's own suffix or a typo
    ("wh1000xm5" vs "wh1000xm5b", "wh1000xm5" vs "whi000xm5"). That is NOT treated as a match: it only
    keeps the candidate open (uncertain) so an AI check or the buyer can decide. A changed digit
    ("xm5" vs "xm6", "450" vs "550") always means a different model.
    """
    if not a or not b:
        return "unknown"
    if a == b:
        return "same"
    short, long_ = sorted((a, b), key=len)
    if len(short) >= 5 and long_.startswith(short):
        extra = long_[len(short):]
        return "near" if extra.isalpha() and len(extra) <= 2 else "different"
    if len(a) == len(b) and len(a) >= 5:
        diffs = [(x, y) for x, y in zip(a, b) if x != y]
        if len(diffs) == 1:
            x, y = diffs[0]
            return "different" if x.isdigit() and y.isdigit() else "near"
    return "different"


# Words that look like a model number in a title but aren't ("Life 30 Hours", "Upto 50", "Pack 2")
NOT_MODEL_WORDS = {"upto", "up", "life", "hours", "hrs", "playtime", "playback", "battery", "pack", "gen", "series",
                   "size", "model", "with", "and", "only", "min", "mins", "db", "mah", "ipx", "ip", "bt", "v", "type"}


def base_model(model: str | None, title: str) -> str | None:
    """The model number that names a product family (all its colours/variants), for grouping.
    Uses the page's model field when there is one, else the strongest model-like token in the title."""
    if model:
        return model
    best = None
    for t in title_models(title):
        letters = re.match(r"[a-z]+", t)
        if letters and letters.group(0) in NOT_MODEL_WORDS:
            continue
        digits = sum(ch.isdigit() for ch in t)
        letters_after = bool(re.search(r"\d[a-z]", t))
        if digits >= 3 or letters_after:
            rank = (digits, len(t))
            if best is None or rank > best[0]:
                best = (rank, t)
    return best[1] if best else None


def same_brand(a: str | None, b: str | None) -> bool:
    """'boat' and 'boatlifestylein' (a shop's odd brand field) count as the same brand."""
    if not a or not b:
        return True
    return a == b or (min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a)))


def normalise_title(title: str) -> str:
    tokens = re.sub(r"[^a-z0-9 ]", " ", title.lower()).split()
    return " ".join(t for t in tokens if t not in STOPWORDS)


def title_models(title: str) -> set[str]:
    """Model-number-like tokens in a title (e.g. 'SP-300'). Used only as supporting evidence."""
    found = set()
    for m in MODEL_RE.findall(title):
        n = norm_model(m)
        if n and re.search(r"[a-z]", n) and re.search(r"\d", n):
            found.add(n)
    return found


def guess_brand(title: str, brand: str | None) -> str | None:
    b = (brand or (title.split()[0] if title.split() else "")).strip().lower()
    return re.sub(r"[^a-z0-9]", "", b) or None


def detect_category(title: str, hint: str | None = None) -> str:
    if hint:
        return hint.lower()
    from .criteria import detect_category as by_words
    return by_words(title)


def key_for(title: str, brand: str | None, model: str | None) -> dict:
    return {"title": title, "title_norm": normalise_title(title), "brand": guess_brand(title, brand),
            "model": norm_model(model), "title_models": title_models(title)}


def similarity(a: dict, b: dict) -> float:
    brand_factor = 1.0 if same_brand(a["brand"], b["brand"]) else 0.5
    if a["model"] and b["model"]:
        rel = model_relation(a["model"], b["model"])
        return brand_factor * {"same": 1.0, "near": 0.9}.get(rel, 0.2)
    a_models = a["title_models"] | ({a["model"]} if a["model"] else set())
    b_models = b["title_models"] | ({b["model"]} if b["model"] else set())
    if a_models & b_models:
        return brand_factor * 0.95
    score = fuzz.token_set_ratio(a["title_norm"], b["title_norm"]) / 100
    a_nums, b_nums = model_numbers(a["title_norm"]), model_numbers(b["title_norm"])
    if a_nums and b_nums and not (a_nums & b_nums):
        score = min(score, 0.5)  # "Rockerz 450" vs "Rockerz 550": different models
    return brand_factor * score


UNIT_RE = re.compile(r"^\d+(h|hr|hrs|hours|db|mah|w|gb|tb|mm|cm|hz|khz|mp|inch|in|g|kg|ml|l|m)$")


def model_numbers(title_norm: str) -> set[str]:
    """Bare numbers in a title (450, 2026) that usually name the model; '40db' or '80h' are specs."""
    return {t for t in title_norm.split() if t.isdigit() and 2 <= len(t) <= 5 and not UNIT_RE.match(t)}


# For these categories an exact match needs the configuration confirmed on both pages
REQUIRED_VARIANT_KEYS = {"laptops": {"ram_gb", "storage_gb"}, "phones": {"ram_gb", "storage_gb"},
                         "tablets": {"storage_gb"}}
CONF_RANK = {"exact": 3, "probable": 2, "uncertain": 1, "none": 0}
STRONG_IDS = ("gtin", "mpn", "model")
RETAILER_IDS = ("asin", "fsn", "croma_sku", "rd_sku")


def variant_ids(v: Product) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for i in v.identifiers:
        out.setdefault(i.id_type, set()).add(i.value)
    if v.model:
        out.setdefault("model", set()).add(v.model)
    return out


def variant_attrs(v: Product) -> dict:
    return v.attributes or attributes_from(v.title, v.specs, v.category)


def assess(key: dict, ids: dict[str, str], attrs: dict, v: Product) -> tuple[str, float, list[str]]:
    """Judge one candidate variant. Returns (confidence, score, reasons)."""
    reasons: list[str] = []
    vids = variant_ids(v)
    # Stage 1: identifiers
    id_hit, id_conflict, near_model = None, None, None
    for t in RETAILER_IDS:
        if t in ids and ids[t] in vids.get(t, set()):
            id_hit = id_hit or f"Same {t.upper()} ({ids[t]})"
    model_ids = vids.get("mpn", set()) | vids.get("model", set())
    for t in STRONG_IDS:
        if t in ids and t in vids:
            if ids[t] in vids[t]:
                id_hit = id_hit or f"Same {'GTIN/EAN' if t == 'gtin' else 'model number'} ({ids[t]})"
            elif t == "gtin":
                id_conflict = f"Different GTIN/EAN: {ids[t]} vs {', '.join(sorted(vids[t]))}"
            elif ids[t] not in model_ids:
                near = sorted(m for m in model_ids if model_relation(ids[t], m) == "near")
                if near:
                    near_model = f"Model numbers nearly match ({ids[t]} vs {near[0]}): needs checking"
                else:
                    id_conflict = f"Different model number: {ids[t]} vs {', '.join(sorted(vids[t]))}"
    if id_conflict:
        near_model = None
    if id_hit:
        reasons.append(id_hit)
    # Stage 2 + 4: attributes and conflicts
    agree, conflicts = compare(attrs, variant_attrs(v))
    reasons += agree
    if id_conflict:
        conflicts.insert(0, id_conflict)
    if conflicts:
        return "none", 0.0, reasons + conflicts
    # Stage 3: title (supporting evidence only)
    t_sim = similarity(key, key_for(v.title, v.brand, v.model))
    if not same_brand(key["brand"], v.brand):
        return "none", t_sim, reasons + [f"Different brand: {key['brand']} vs {v.brand}"]
    reasons.append(f"Title similarity {t_sim:.2f}")
    if near_model and not id_hit:
        # Close but not identical model numbers: never matched by rules alone
        return "uncertain", max(t_sim, MAYBE), reasons + [near_model]
    variant_keys = {"ram_gb", "storage_gb", "colour", "capacity_l", "capacity_kg", "size", "screen_in"}
    relevant = ((set(attrs) | set(variant_attrs(v))) & variant_keys) | REQUIRED_VARIANT_KEYS.get(v.category, set())
    confirmed = {a.split(" (")[0].replace("Same ", "") for a in agree}
    unknown_variant_attrs = [k for k in relevant if not (k in attrs and k in variant_attrs(v))]
    if id_hit and not unknown_variant_attrs:
        return "exact", 1.0, reasons
    if id_hit:
        reasons.append("Variant details not stated on both pages: " + ", ".join(sorted(unknown_variant_attrs)))
        return "probable", 0.9, reasons
    if t_sim >= SAME and not unknown_variant_attrs:
        return "probable", t_sim, reasons
    if t_sim >= SAME:
        reasons.append("Variant details not stated on both pages: " + ", ".join(sorted(unknown_variant_attrs)))
        return "uncertain", t_sim, reasons
    if t_sim >= MAYBE:
        return "uncertain", t_sim, reasons
    return "none", t_sim, reasons


def match_variant(db: Session, key: dict, category: str, ids: dict[str, str], attrs: dict):
    """Best existing variant for a listing. Returns (variant|None, confidence, score, reasons, uncertain_candidates)."""
    candidates = {p.id: p for p in db.scalars(select(Product).where(Product.category == category))}
    if category == "general" and key["title_models"]:
        # The title didn't reveal the category (e.g. "SONY WH-1000XM5 Wireless ..."): look in every
        # category for products sharing a model-number token.
        for p in db.scalars(select(Product).where(Product.category != "general")):
            if key["title_models"] & (title_models(p.title) | ({p.model} if p.model else set())):
                candidates[p.id] = p
    for t, val in ids.items():   # identifier hits in any category
        for ident in db.scalars(select(ProductIdentifier).where(ProductIdentifier.id_type == t, ProductIdentifier.value == val)):
            candidates[ident.variant.id] = ident.variant
    best, best_conf, best_score, best_reasons, uncertain = None, "none", 0.0, [], []
    for v in candidates.values():
        conf, score, reasons = assess(key, ids, attrs, v)
        if conf == "uncertain":
            uncertain.append((v, score, reasons))
        if (CONF_RANK[conf], score) > (CONF_RANK[best_conf], best_score):
            best, best_conf, best_score, best_reasons = v, conf, score, reasons
    if best_conf == "probable":
        # Ambiguous: several different variants fit equally well (e.g. the listing doesn't state its
        # colour and both the Black and the Blue variant exist). Don't pick one: keep it uncertain.
        rivals = [v for v in candidates.values() if v is not best and assess(key, ids, attrs, v)[0] == "probable"]
        if rivals:
            why = best_reasons + [f"Also fits {len(rivals)} other variant(s); the page doesn't say which one"]
            return None, "none", 0.0, [], [(best, best_score, why)] + [(r, best_score, why) for r in rivals][:2]
    if best_conf in ("exact", "probable"):
        return best, best_conf, best_score, best_reasons, [u for u in uncertain if u[0] is not best]
    return None, "none", 0.0, [], sorted(uncertain, key=lambda u: -u[1])[:3]
