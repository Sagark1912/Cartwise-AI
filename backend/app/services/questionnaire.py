"""Product-specific questions.

Each answer option carries weights on the category's criteria (see criteria.py), so the
recommendation can be traced back to what the user said. Options can also carry hard
requirements ("Wireless only" -> wireless >= 0.5). The budget question is built from the
real prices CartWise has seen in this category.

When an AI key is set, questions are generated for the specific product (using its specs),
validated against the category's criteria, and cached. The built-in sets below are the
fallback and the reference for what good questions look like.
"""
import hashlib
import json

from sqlalchemy.orm import Session

from ..db import AICache, Product, save_ai_cache
from . import llm
from .criteria import criteria_for


def Q(qid, text, options, multi=False):
    return {"id": qid, "text": text, "multi": multi, "options": options}


def O(label, weights=None, require=None):
    o = {"label": label, "weights": weights or {}}
    if require:
        o["require"] = require
    return o


BANKS = {
    "laptops": [
        Q("use", "What will you mainly use this laptop for?", [
            O("College work & browsing", {"battery": 2, "portability": 2, "performance": 0.5}),
            O("Programming / development", {"performance": 2.5, "display": 1, "battery": 1, "storage": 1}),
            O("Video editing / design", {"performance": 3, "graphics": 2.5, "display": 2.5, "cooling": 1.5, "storage": 1.5}),
            O("Gaming", {"graphics": 3.5, "performance": 2.5, "cooling": 2.5, "display": 1.5}),
            O("Office work & meetings", {"battery": 2, "portability": 1.5, "build": 1}),
        ]),
        Q("apps", "Which kind of software will you run?", [
            O("Browser, Office, Zoom", {"battery": 1}),
            O("VS Code, Android Studio, Docker", {"performance": 2, "storage": 1}),
            O("Premiere / DaVinci / Photoshop", {"performance": 2, "graphics": 2, "display": 1}),
            O("AAA games / Blender / 3D", {"graphics": 3, "cooling": 1.5}),
        ]),
        Q("battery", "How many hours of battery do you need away from a charger?", [
            O("2–4 hours is fine", {"battery": -0.5}),
            O("5–7 hours", {"battery": 1.5}),
            O("8+ hours (full day)", {"battery": 3}, {"battery": 0.4}),
        ]),
        Q("priority", "Is portability or performance more important?", [
            O("Portability (light, carry daily)", {"portability": 3, "battery": 1}),
            O("Balanced", {"portability": 1, "performance": 1}),
            O("Performance (it mostly stays on a desk)", {"performance": 2.5, "cooling": 1.5, "portability": -1}),
        ]),
    ],
    "phones": [
        Q("priority", "What matters most to you?", [
            O("Camera", {"camera": 3.5}), O("Gaming & performance", {"performance": 3.5, "display": 1}),
            O("Battery life", {"battery": 3.5, "charging": 1}), O("All-round balance", {"camera": 1, "battery": 1, "performance": 1, "software": 1}),
        ]),
        Q("usage", "How heavily do you use your phone each day?", [
            O("Light (calls, WhatsApp)", {"battery": 0.5}),
            O("Moderate (social media, videos)", {"battery": 1.5, "display": 1}),
            O("Heavy (6+ hours screen time)", {"battery": 3, "charging": 1.5}),
        ]),
        Q("photos", "Do you take many photos and videos?", [
            O("Rarely"), O("Sometimes", {"camera": 1}), O("A lot, including at night", {"camera": 3}),
        ]),
        Q("games", "Do you play high-performance games (BGMI, Genshin, COD)?", [
            O("No"), O("Casual games", {"performance": 1}), O("Yes, regularly", {"performance": 3, "display": 1.5}),
        ]),
    ],
    "headphones": [
        Q("use", "What will you mostly use them for?", [
            O("Music", {"sound": 3, "comfort": 1}), O("Gaming", {"latency": 3, "mic": 1.5, "comfort": 1}),
            O("Meetings & calls", {"mic": 3.5, "comfort": 1.5, "anc": 1}), O("Travel & commute", {"anc": 2.5, "battery": 2, "comfort": 1.5}),
            O("Gym & workouts", {"workout": 3.5, "durability": 1.5, "sound": -0.5}),
        ]),
        Q("connection", "Wired or wireless?", [
            O("Wireless only", {"wireless": 2}, {"wireless": 0.5}), O("Wired is fine", {"wireless": -0.4}), O("No preference"),
        ]),
        Q("anc", "Is noise cancellation important?", [
            O("Yes, must have", {"anc": 3.5}, {"anc": 0.5}), O("Nice to have", {"anc": 1}), O("Not needed", {"anc": -3}),
        ]),
        Q("mic", "How important is microphone quality?", [
            O("Very (daily calls)", {"mic": 3}), O("Somewhat", {"mic": 1}), O("Not important", {"mic": -3}),
        ]),
        Q("hours", "How many hours a day will you use them?", [
            O("Under 1 hour"), O("1–3 hours", {"comfort": 1, "battery": 0.5}), O("More than 3 hours", {"comfort": 2.5, "battery": 2}),
        ]),
        Q("priority", "If you had to pick one, what matters most?", [
            O("Sound quality", {"sound": 5}), O("Comfort for long use", {"comfort": 5}),
            O("Battery life", {"battery": 5}), O("Value for money", {"_price": 3}),
        ]),
    ],
    "monitors": [
        Q("use", "What will you mainly use the monitor for?", [
            O("Office & coding", {"sharpness": 2.5, "size": 1, "ports": 1}),
            O("Competitive gaming", {"smoothness": 3.5}),
            O("Photo / video editing", {"color": 3.5, "sharpness": 2}),
            O("Movies & casual use", {"size": 1.5, "color": 1}),
        ]),
        Q("laptop", "Will you connect a laptop with USB-C?", [
            O("Yes, one-cable USB-C would be great", {"ports": 3}), O("No, HDMI is fine"),
        ]),
        Q("hours", "How many hours a day will you look at it?", [
            O("Under 3"), O("3–8 hours", {"sharpness": 1, "build": 1}), O("8+ hours", {"sharpness": 1.5, "build": 1.5}),
        ]),
    ],
    "keyboards": [
        Q("use", "What will you mostly do with it?", [
            O("Typing / coding", {"typing": 3}), O("Gaming", {"typing": 2, "build": 1}), O("Office / general", {"noise": 1}),
        ]),
        Q("noise", "Does noise matter (shared room / calls)?", [O("Yes, keep it quiet", {"noise": 3}), O("Not really")]),
        Q("connection", "Wired or wireless?", [O("Wireless", {"wireless": 2, "battery": 1}, {"wireless": 0.5}), O("Wired"), O("No preference")]),
    ],
    "mice": [
        Q("use", "What will you mostly use it for?", [O("Gaming", {"precision": 3}), O("Office work", {"comfort": 2}), O("Design work", {"precision": 2, "comfort": 1})]),
        Q("hours", "How many hours a day?", [O("Under 2"), O("2–6", {"comfort": 1}), O("6+", {"comfort": 2.5})]),
        Q("connection", "Wired or wireless?", [O("Wireless", {"wireless": 2}, {"wireless": 0.5}), O("Wired"), O("No preference")]),
    ],
    "cameras": [
        Q("use", "What will you shoot most?", [
            O("Travel & family photos", {"image": 2, "portability": 2, "ease": 1}), O("Vlogging / YouTube", {"video": 3, "autofocus": 2}),
            O("Wildlife / sports", {"autofocus": 3, "image": 1.5}), O("Weddings / professional", {"image": 3, "autofocus": 2, "battery": 1.5}),
        ]),
        Q("level", "What's your experience level?", [O("Beginner", {"ease": 2.5}), O("Some experience", {"ease": 1}), O("Advanced")]),
        Q("video", "How important is video?", [O("Main use", {"video": 3}), O("Some", {"video": 1}), O("Photos only", {"video": -1})]),
    ],
    "televisions": [
        Q("room", "How big is the room / viewing distance?", [O("Small bedroom", {"size": -0.5}), O("Medium living room", {"size": 1.5}), O("Large hall", {"size": 3})]),
        Q("use", "What will you watch most?", [
            O("OTT movies & series", {"picture": 3, "smart": 1.5}), O("Sports & news", {"picture": 1.5, "sound": 1}),
            O("Gaming (PS5 / Xbox)", {"gaming": 3.5, "picture": 1.5}), O("Kids & casual", {"smart": 1.5, "service": 1}),
        ]),
        Q("sound", "Will you add a soundbar?", [O("No, TV speakers only", {"sound": 2.5}), O("Yes / already have one", {"sound": -0.5})]),
    ],
    "smartwatches": [
        Q("use", "What do you want it for most?", [O("Fitness & health tracking", {"health": 3}), O("Notifications & calls", {"calls": 3}), O("Style & basic use", {"display": 1.5, "build": 1})]),
        Q("charge", "How often are you OK charging it?", [O("Daily is fine"), O("Every few days", {"battery": 1.5}), O("Once a week or less", {"battery": 3})]),
    ],
    "tablets": [
        Q("use", "What will you use the tablet for?", [O("Studies & notes", {"pen": 3, "battery": 1}), O("Movies & reading", {"display": 2.5, "battery": 1.5}), O("Gaming", {"performance": 3}), O("Drawing", {"pen": 3.5, "display": 1.5})]),
    ],
    "speakers": [
        Q("use", "Where will you use it?", [O("Room / desk", {"sound": 2}), O("Parties & outdoors", {"loudness": 3, "battery": 2, "durability": 1.5}), O("With the TV", {"connectivity": 2.5, "sound": 2})]),
    ],
    "appliances": [
        Q("household", "How many people will use it?", [O("1–2 people", {"capacity": -0.5}), O("3–4 people", {"capacity": 1.5}), O("5 or more", {"capacity": 3})]),
        Q("usage", "How often will it run?", [O("Occasionally"), O("Daily", {"efficiency": 2, "durability": 1.5}), O("Many hours every day", {"efficiency": 3.5, "durability": 2})]),
        Q("noise", "Does noise matter (bedroom / small flat)?", [O("Yes, keep it quiet", {"noise": 3}), O("Not much")]),
        Q("service", "How important is after-sales service where you live?", [O("Very important", {"service": 3}), O("Normal", {"service": 1})]),
    ],
}
GENERAL_BANK = [
    Q("use", "Who is it for?", [O("Just me"), O("A gift", {"quality": 1.5}), O("Family use", {"durability": 1.5}), O("Work", {"quality": 1, "durability": 1})]),
    Q("priority", "What matters most to you?", [O("Lowest price", {"value": 2, "_price": 3}), O("Best quality", {"quality": 3}), O("Will it last", {"durability": 3}), O("Easy to use", {"ease": 3})]),
]


def round_price(x: float) -> int:
    for step in (100000, 10000, 1000, 500, 100):
        if x >= step * 3:
            return int(round(x / step) * step)
    return int(round(x / 50) * 50) or 50


def budget_question(prices: list[float]) -> dict:
    """Budget options from real prices CartWise has seen in this category."""
    prices = sorted(p for p in prices if p)
    if len(prices) >= 3:
        cuts = sorted({round_price(prices[len(prices) // 4]), round_price(prices[len(prices) // 2]),
                       round_price(prices[(3 * len(prices)) // 4])})
    elif prices:
        p = prices[0]
        cuts = sorted({round_price(p * 0.75), round_price(p), round_price(p * 1.5)})
    else:
        cuts = []
    opts = [{"label": f"Up to ₹{c:,}", "weights": {}, "max_price": c} for c in cuts]
    opts.append({"label": "No fixed limit", "weights": {}, "max_price": None})
    return {"id": "budget", "text": "What is your budget?", "multi": False, "options": opts}


def _valid(questions: list, category: str) -> list[dict]:
    keys = {c["key"] for c in criteria_for(category)}
    out = []
    for i, q in enumerate(questions or []):
        if not isinstance(q, dict) or not q.get("text") or not q.get("options"):
            continue
        opts = []
        for o in q["options"][:5]:
            if not isinstance(o, dict) or not o.get("label"):
                continue
            w = {}
            for item in o.get("weights") or []:
                if isinstance(item, dict) and item.get("criterion") in keys:
                    try:
                        w[item["criterion"]] = max(-1.0, min(4.0, float(item.get("weight", 0))))
                    except (TypeError, ValueError):
                        pass
            opts.append({"label": str(o["label"])[:80], "weights": w})
        if len(opts) >= 2:
            out.append({"id": f"ai{i}", "text": str(q["text"])[:160], "multi": False, "options": opts})
    return out[:6]


def landscape(db: Session, product: Product) -> dict:
    """What the shortlisted products actually offer: which criteria have evidence on at least one
    product, and which differ between products. Used to choose and phrase the questions."""
    from sqlalchemy import select
    from .criteria import spec_scores
    from .reviews import criterion_scores
    from .sources import same_world
    products = [p for p in db.scalars(select(Product).where(Product.category == product.category)).all()
                if same_world(p, product)][:40] or [product]
    per = {}
    for p in products:
        titles = " | ".join(l.title for l in p.listings) or p.title
        sc = {k: v[0] for k, v in spec_scores(product.category, p.specs or {}, titles).items()}
        rv = criterion_scores([r for l in p.listings for r in l.reviews], product.category)
        for k, a in rv.items():
            if a["score"] is not None and a["mentions"] >= 2:
                sc.setdefault(k, a["score"])
        per[p.id] = sc
    crit = criteria_for(product.category)
    available = {c["key"]: any(c["key"] in s and s[c["key"]] >= 0.5 for s in per.values()) for c in crit}
    evidence = {c["key"]: any(c["key"] in s for s in per.values()) for c in crit}
    differs = []
    for c in crit:
        vals = [s[c["key"]] for s in per.values() if c["key"] in s]
        if len(vals) >= 2 and max(vals) - min(vals) >= 0.25:
            differs.append(c["key"])
    return {"products": len(per), "available": available, "evidence": evidence, "differs": differs,
            "labels": {c["key"]: c["label"] for c in crit}}


def adapt(questions: list[dict], land: dict) -> tuple[list[dict], list[str]]:
    """Don't ask for a hard requirement nothing offers; ask first about criteria that differ."""
    notes, out = [], []
    for q in questions:
        q = {**q, "options": [dict(o) for o in q["options"]]}
        for o in q["options"]:
            for k in list((o.get("require") or {}).keys()):
                if not land["available"].get(k):
                    o.pop("require", None)
                    o["note"] = f"None of the {land['products']} product(s) found so far state {land['labels'].get(k, k)}."
                    notes.append(f"No product found so far confirms {land['labels'].get(k, k)}, so it's treated as a preference, not a must-have.")
        touched = {k for o in q["options"] for k in o.get("weights", {})}
        q["relevance"] = 2 if touched & set(land["differs"]) else (1 if any(land["evidence"].get(k) for k in touched) else 0)
        out.append(q)
    out.sort(key=lambda q: -q["relevance"])          # stable: keeps the bank's order within a level
    return out[:5], sorted(set(notes))


def ai_questions(db: Session, product: Product, land: dict | None = None) -> list[dict] | None:
    crit = criteria_for(product.category)
    specs = {k: v["value"] for k, v in (product.specs or {}).items()}
    land = land or landscape(db, product)
    key = hashlib.sha256(f"q2|{product.category}|{product.title}|{json.dumps(specs, sort_keys=True)}|"
                         f"{json.dumps(land['differs'])}|{json.dumps(land['available'], sort_keys=True)}".encode()).hexdigest()
    cached = db.get(AICache, key)
    if cached:
        return cached.value.get("questions")
    examples = BANKS.get(product.category, GENERAL_BANK)[:2]
    context = {"criteria_that_differ_between_products": [land["labels"][k] for k in land["differs"]],
               "features_no_product_offers": [land["labels"][k] for k, v in land["available"].items() if not v and land["evidence"].get(k)],
               "products_found": land["products"]}
    out = llm.generate_questions(product.title, product.category, specs, crit, examples, context)
    if not out:
        return None
    qs = _valid(out.get("questions"), product.category)
    if len(qs) < 3:
        return None
    save_ai_cache(db, key, "questions", {"questions": qs})
    return qs


def priority_question(category: str, land: dict | None = None) -> dict:
    """'What matters most?' built from the category's own criteria (those with evidence first),
    so the buyer's single biggest priority always gets a strong weight."""
    crit = criteria_for(category)
    if land:
        crit = sorted(crit, key=lambda c: (not land["evidence"].get(c["key"]), c["key"] not in land["differs"]))
    opts = [{"label": c["label"][0].upper() + c["label"][1:], "weights": {c["key"]: 5}} for c in crit[:5]]
    opts.append({"label": "Value for money", "weights": {"_price": 3}})
    return {"id": "priority", "text": "If you had to pick one, what matters most?", "multi": False, "options": opts}


def category_prices(db: Session, product: Product) -> list[float]:
    """Real prices seen in this category (demo products only count for demo products)."""
    from sqlalchemy import select
    from .prices import total_cost
    from .sources import same_world
    out = []
    for p in db.scalars(select(Product).where(Product.category == product.category)):
        if same_world(p, product):
            out += [total_cost(l) for l in p.listings if l.price and l.match_confidence != "uncertain"]
    return out


def questions_for(db: Session, product: Product, category_prices: list[float] | None = None) -> dict:
    if category_prices is None:
        category_prices = globals()["category_prices"](db, product)
    land = landscape(db, product)
    qs, source = None, "built-in"
    if llm.enabled():
        qs = ai_questions(db, product, land)
        source = "ai" if qs else source
    if not qs:
        qs = BANKS.get(product.category, GENERAL_BANK)
    qs, notes = adapt(qs, land)
    if not any(q["id"] == "priority" for q in qs):
        qs = qs + [priority_question(product.category, land)]
    return {"category": product.category, "source": source, "skippable": True, "allow_notes": True,
            "based_on": {"products_found": land["products"],
                         "criteria_that_differ": [land["labels"][k] for k in land["differs"]]},
            "notes": notes, "questions": qs + [budget_question(category_prices)]}
