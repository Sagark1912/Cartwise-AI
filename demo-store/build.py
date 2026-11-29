"""Builds the CartWise demo store: two fictional shops selling the same headphones.

Run:  python demo-store/build.py
Writes demo-store/catalog.json and static product pages under demo-store/<store>/.

Everything here is clearly fictional demo data (made-up brands, made-up shops),
so the extension can be tested end to end without touching a real store.
"""
import json
import random
from datetime import date, timedelta
from difflib import SequenceMatcher
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TODAY = date(2026, 11, 28)  # fixed so the generated files are reproducible

STORES = {
    "shopkart-demo": {"name": "ShopKart", "color": "#2f6fed"},
    "buybazaar-demo": {"name": "BuyBazaar", "color": "#e2552b"},
}

# Each product: shared facts + what reviewers like / dislike (used to generate reviews).
PRODUCTS = [
    {
        "key": "sp300",
        "brand": "Sonix",
        "model": "SP-300",
        "pros": [
            "Battery easily lasts a full week of daily commuting.",
            "Very light and comfortable, I wear them for hours on the bus.",
            "Great value for the price, does everything I need.",
            "The 40 hour battery claim is real, charged it once in ten days.",
            "Comfortable ear cushions, no pain even after long use.",
            "Pairs quickly with my phone and laptop.",
        ],
        "cons": [
            "Sound is average, the bass gets muddy at high volume.",
            "Build feels plasticky, the hinge creaks.",
            "Mic is poor on calls when it is windy outside.",
            "Sound quality is flat, not for serious music lovers.",
        ],
        "mixed": ["Decent headphones for the price but sound is just okay."],
    },
    {
        "key": "ax9",
        "brand": "Aurora",
        "model": "AX9",
        "pros": [
            "Sound is incredibly detailed, I hear things in songs I never noticed.",
            "Wide soundstage and tight bass, studio quality sound.",
            "Premium build, metal headband feels sturdy and durable.",
            "Plush cushions, very comfortable for long listening sessions.",
            "Best sound I have owned, worth every rupee for music.",
            "Clear vocals and excellent instrument separation.",
        ],
        "cons": [
            "Expensive, the price is hard to justify for casual use.",
            "Battery only lasts about 20 hours, I charge it often.",
            "Heavy for commuting, my neck hurts after a long trip.",
            "The case is bulky and does not fit in my bag.",
        ],
        "mixed": ["Amazing sound but heavy and the battery could be better."],
    },
    {
        "key": "fbr2",
        "brand": "FitBeat",
        "model": "FBR-2",
        "pros": [
            "Stays secure in my ears during runs and gym workouts.",
            "Sweat proof, survived months of daily gym sessions.",
            "Very durable, dropped them many times and they still work.",
            "Fit is great for workouts, never falls out.",
            "Good for the gym, the ear hooks are comfortable.",
        ],
        "cons": [
            "Sound is thin with weak bass.",
            "Battery lasts only about 6 hours.",
            "Calls echo and people cannot hear me clearly.",
            "Not comfortable for long sitting sessions, ear hooks press.",
        ],
        "mixed": ["Fine for the gym, but the sound and battery are average."],
    },
]

# Per-store listing details. Titles differ on purpose so matching has real work to do.
LISTINGS = [
    # Sonix SP-300
    dict(product="sp300", store="shopkart-demo", slug="sonix-pulse-300",
         title="Sonix Pulse 300 Wireless Bluetooth Headphones (SP-300), Black",
         price=1999, delivery_fee=0, delivery_days=2, seller="ShopKart Retail", seller_rating=4.6,
         rating=4.2, base_price=2199),
    dict(product="sp300", store="buybazaar-demo", slug="sonix-sp300-over-ear",
         title="SONIX Pulse300 Over Ear Headphone SP300 with 40H Battery",
         price=1849, delivery_fee=49, delivery_days=5, seller="AudioHub", seller_rating=4.1,
         rating=4.1, base_price=2049),
    # Aurora AX9
    dict(product="ax9", store="shopkart-demo", slug="aurora-studio-x9",
         title="Aurora Studio X9 Over-Ear Hi-Res Headphones (AX9)",
         price=12499, delivery_fee=0, delivery_days=3, seller="ShopKart Retail", seller_rating=4.6,
         rating=4.6, base_price=13499),
    dict(product="ax9", store="buybazaar-demo", slug="aurora-ax9-studio",
         title="Aurora AX9 Studio X9 Wireless Headphones - Hi-Res Audio",
         price=11990, delivery_fee=0, delivery_days=4, seller="Aurora Official", seller_rating=4.8,
         rating=4.7, base_price=12990),
    # FitBeat FBR-2
    dict(product="fbr2", store="shopkart-demo", slug="fitbeat-run-2",
         title="FitBeat Run 2 Sports Earbuds (FBR-2) Sweatproof",
         price=2499, delivery_fee=0, delivery_days=1, seller="ShopKart Retail", seller_rating=4.6,
         rating=4.0, base_price=2599),
    dict(product="fbr2", store="buybazaar-demo", slug="fitbeat-fbr2-earbuds",
         title="FitBeat FBR2 Run Earbuds for Gym and Running",
         price=2299, delivery_fee=0, delivery_days=6, seller="QuickDeals", seller_rating=3.6,
         rating=4.8, base_price=2399, suspicious=True),
]

NAMES = ["Aarav", "Diya", "Kabir", "Meera", "Rohan", "Isha", "Arjun", "Sana", "Vikram",
         "Neha", "Karan", "Priya", "Aditya", "Riya", "Farhan", "Tanvi", "Siddharth", "Anaya"]


OPENERS = ["Bought these last month.", "Using them for three weeks now.", "Got them in a sale.",
           "Second pair I have owned.", "Gifted to myself after exams.", "Ordered after reading reviews.",
           "My brother recommended them.", "Replaced my old pair with these.", "", "", ""]
CLOSERS = ["Overall happy.", "Would buy again.", "Think before buying.", "Delivery was on time.",
           "Packaging was fine.", "Not sure I would recommend.", "", "", ""]


def _too_similar(text, existing):
    return any(SequenceMatcher(None, text.lower(), e.lower()).ratio() >= 0.8 for e in existing)


def make_reviews(prod, listing, rng):
    reviews, texts = [], []
    while len(reviews) < 14:
        kind = rng.choices(["pro", "con", "mixed"], weights=[6, 3, 1])[0]
        if kind == "pro":
            body = " ".join(rng.sample(prod["pros"], 2))
            rating = rng.choice([4, 5, 5])
        elif kind == "con":
            body = " ".join(rng.sample(prod["cons"], 2))
            rating = rng.choice([1, 2, 2])
        else:
            body = rng.choice(prod["mixed"])
            rating = 3
        text = " ".join(x for x in (rng.choice(OPENERS), body, rng.choice(CLOSERS)) if x)
        if _too_similar(text, texts):
            continue  # keep generated demo reviews distinct, so only the planted pattern is flagged
        texts.append(text)
        reviews.append({
            "author": rng.choice(NAMES),
            "rating": rating,
            "text": text,
            "date": (TODAY - timedelta(days=rng.randint(3, 120))).isoformat(),
            "helpful": rng.randint(0, 60),
        })
    if listing.get("suspicious"):
        # A burst of short, near-identical 5-star reviews within two days: the pattern
        # the "signals" checker is meant to flag. Demo data only.
        burst_day = TODAY - timedelta(days=9)
        for i in range(9):
            reviews.append({
                "author": rng.choice(NAMES),
                "rating": 5,
                "text": rng.choice(["Super product, must buy!", "Super product must buy!!", "Superb product, must buy"]),
                "date": (burst_day - timedelta(days=i % 2)).isoformat(),
                "helpful": 0,
            })
    return reviews


def make_history(listing, rng):
    """60 days of demo prices ending at today's price."""
    points, price = [], listing["base_price"]
    for d in range(60, 0, -1):
        if rng.random() < 0.12:
            price = round(listing["base_price"] * rng.uniform(0.9, 1.05) / 10) * 10 - 1
        points.append([(TODAY - timedelta(days=d)).isoformat(), price])
    points.append([TODAY.isoformat(), listing["price"]])
    return points


def page_html(listing):
    store = STORES[listing["store"]]
    ld = {
        "@context": "https://schema.org", "@type": "Product",
        "name": listing["title"], "brand": {"@type": "Brand", "name": listing["brand"]},
        "mpn": listing["model"], "sku": f'{listing["store"][:2].upper()}-{listing["slug"]}',
        "offers": {"@type": "Offer", "price": listing["price"], "priceCurrency": "INR",
                   "seller": {"@type": "Organization", "name": listing["seller"]}},
        "aggregateRating": {"@type": "AggregateRating", "ratingValue": listing["rating"],
                            "reviewCount": len(listing["reviews"])},
    }
    reviews = "\n".join(
        f'''      <article class="review" data-cw="review">
        <div><span class="stars" data-cw="review-rating" data-value="{r["rating"]}">{"★" * r["rating"]}{"☆" * (5 - r["rating"])}</span>
        <b>{escape(r["author"])}</b> · <time data-cw="review-date" datetime="{r["date"]}">{r["date"]}</time></div>
        <p data-cw="review-text">{escape(r["text"])}</p>
        <small data-cw="review-helpful">{r["helpful"]} people found this helpful</small>
      </article>''' for r in listing["reviews"])
    fee = "FREE delivery" if not listing["delivery_fee"] else f'₹{listing["delivery_fee"]} delivery'
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(listing["title"])} | {store["name"]} (demo)</title>
<script type="application/ld+json">{json.dumps(ld)}</script>
<style>
 body{{font-family:system-ui,sans-serif;margin:0;background:#f6f6f8;color:#222}}
 header{{background:{store["color"]};color:#fff;padding:14px 24px;font-weight:700;font-size:20px}}
 header small{{font-weight:400;opacity:.85;margin-left:8px}}
 main{{max-width:900px;margin:24px auto;background:#fff;padding:24px;border-radius:12px}}
 .price{{font-size:28px;font-weight:700;margin:8px 0}} .meta{{color:#555}}
 .review{{border-top:1px solid #eee;padding:12px 0}} .stars{{color:#f5a623}}
 .banner{{background:#fff4d6;padding:8px 12px;border-radius:8px;font-size:13px}}
</style></head>
<body data-cw-store="{listing["store"]}">
<header>{store["name"]}<small>demo store · fictional products for testing CartWise AI</small></header>
<main data-cw="product">
  <p class="banner">This is a demo page. Prices, sellers and reviews are made up.</p>
  <h1 data-cw="title">{escape(listing["title"])}</h1>
  <p class="meta">Brand: <span data-cw="brand">{listing["brand"]}</span> · Model: <span data-cw="model">{listing["model"]}</span></p>
  <div class="price" data-cw="price" data-value="{listing["price"]}">₹{listing["price"]:,}</div>
  <p class="meta"><span data-cw="delivery" data-fee="{listing["delivery_fee"]}" data-days="{listing["delivery_days"]}">{fee} · arrives in {listing["delivery_days"]} days</span></p>
  <p class="meta">Sold by <span data-cw="seller" data-rating="{listing["seller_rating"]}">{listing["seller"]}</span> ({listing["seller_rating"]}★ seller)</p>
  <p class="meta">Rating: <span data-cw="rating" data-value="{listing["rating"]}">{listing["rating"]}</span> / 5 from {len(listing["reviews"])} reviews</p>
  <h2>Customer reviews</h2>
{reviews}
</main></body></html>
'''


def index_html(store_id, items):
    store = STORES[store_id]
    links = "\n".join(f'<li><a href="{l["slug"]}.html">{escape(l["title"])}</a> ₹{l["price"]:,}</li>' for l in items)
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{store["name"]} (demo)</title>
<style>body{{font-family:system-ui,sans-serif;margin:40px}} h1{{color:{store["color"]}}}</style></head>
<body><h1>{store["name"]} <small>(demo store)</small></h1><ul>{links}</ul>
<p><a href="../index.html">All demo stores</a></p></body></html>
'''


def main():
    rng = random.Random(42)
    products = {p["key"]: p for p in PRODUCTS}
    out = []
    for l in LISTINGS:
        prod = products[l["product"]]
        item = dict(l)
        item.update(brand=prod["brand"], model=prod["model"], category="headphones", currency="INR",
                    url=f'http://localhost:8000/demo-store/{l["store"]}/{l["slug"]}.html')
        item["reviews"] = make_reviews(prod, l, rng)
        item["history"] = make_history(l, rng)
        item["rating_count"] = len(item["reviews"])
        item.pop("base_price")
        out.append(item)

    for store_id in STORES:
        folder = ROOT / store_id
        folder.mkdir(exist_ok=True)
        items = [l for l in out if l["store"] == store_id]
        for l in items:
            (folder / f'{l["slug"]}.html').write_text(page_html(l), encoding="utf-8")
        (folder / "index.html").write_text(index_html(store_id, items), encoding="utf-8")

    (ROOT / "index.html").write_text(
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>CartWise demo stores</title></head>'
        '<body style="font-family:system-ui;margin:40px"><h1>CartWise demo stores</h1>'
        '<p>Fictional shops for testing the extension.</p><ul>'
        + "".join(f'<li><a href="{s}/index.html">{v["name"]}</a></li>' for s, v in STORES.items())
        + "</ul></body></html>\n", encoding="utf-8")

    catalog = {"generated_for": TODAY.isoformat(), "stores": STORES, "listings": out}
    (ROOT / "catalog.json").write_text(json.dumps(catalog, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {len(out)} demo listings to {ROOT}")


if __name__ == "__main__":
    main()
