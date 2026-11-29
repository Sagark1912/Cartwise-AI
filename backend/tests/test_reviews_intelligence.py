"""Phase 5: review credibility against hand-labelled examples, duplicates, bursts, per-store output."""
import json
from pathlib import Path
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient

from app.main import app
from app.services import credibility
from app.services.criteria import criteria_for

DATA = json.loads((Path(__file__).parent / "data" / "reviews_labelled.json").read_text(encoding="utf-8"))
WORDS = sorted({w for c in criteria_for("headphones") for w in c["words"]})
client = TestClient(app)


def as_reviews(items):
    return [NS(id=i, rating=x["rating"], text=x["text"], review_date=x["date"], helpful=x["helpful"], author=None,
               verified=x["verified"], reviewer_reviews=None, listing=NS(store=x["store"])) for i, x in enumerate(items)]


def classify_dataset():
    items = DATA["reviews"]
    return items, credibility.classify(as_reviews(items), WORDS, DATA["product_text"])


def test_labelled_examples_agree_and_make_no_harmful_errors():
    items, out = classify_dataset()
    agree = sum(o["label"] == x["expected"] for x, o in zip(items, out))
    harmful = [(x["id"], o["label"], o["reasons"]) for x, o in zip(items, out) if o["label"] in x.get("must_not", [])]
    missed = [(x["id"], o["label"], o["reasons"]) for x, o in zip(items, out) if x["expected"] == "suspicious" and o["label"] != "suspicious"]
    assert not harmful, harmful
    assert not missed, missed
    assert agree / len(items) >= 0.85, [(x["id"], x["expected"], o["label"]) for x, o in zip(items, out) if o["label"] != x["expected"]]


def test_every_classification_has_reasons_and_inspectable_signals():
    _, out = classify_dataset()
    for o in out:
        assert o["reasons"]
        for s in o["signals"]:
            assert {"signal", "effect", "explanation"} <= set(s)


def test_short_reviews_are_never_suspicious_on_their_own():
    reviews = as_reviews([{"store": "amazon.in", "rating": r, "verified": None, "helpful": 0, "date": "2026-01-0%d" % (i + 1), "text": t}
                          for i, (r, t) in enumerate([(5, "Good product."), (5, "Nice."), (1, "Bad."), (4, "Value for money."), (5, "Loved it!")])])
    assert all(o["label"] != "suspicious" for o in credibility.classify(reviews, WORDS))


def test_exact_and_near_duplicates_are_grouped():
    items = DATA["reviews"]
    groups = credibility.similarity_groups(as_reviews(items), DATA["product_text"])
    ids = [{items[m]["id"] for m in g["members"]} for g in groups]
    assert {"d1", "d2", "d3", "d4"} <= next(s for s in ids if "d1" in s)
    assert {"n1", "n2"} <= next(s for s in ids if "n1" in s)
    # copy of the product description is recognised as such, not as a fake customer review
    pd = next(g for g in groups if items[g["members"][0]]["id"] in ("pd1", "pd2"))
    assert pd["assessment"] == "product_description"
    # the same review on two stores is a cross-platform group
    x = next(g for g in groups if items[g["members"][0]]["id"] in ("x1", "x2"))
    assert x["platforms"] == ["amazon.in", "croma.com"]


def test_burst_is_analysed_with_context():
    base = [{"store": "amazon.in", "rating": 4, "verified": True, "helpful": 0, "date": f"2026-0{m}-1{d}",
             "text": f"Review number {m}{d} about comfort and battery over several weeks of use."} for m in range(2, 7) for d in range(0, 2)]
    burst = [{"store": "amazon.in", "rating": 5, "verified": False, "helpful": 0, "date": "2026-10-01", "text": f"Wow {i}"} for i in range(8)]
    act = credibility.activity_analysis(as_reviews(base + burst))
    assert act["bursts"] and act["bursts"][0]["count"] >= 8
    assert any("Festive" in c for c in act["bursts"][0]["context"])   # 1 Oct falls in the festive sale period
    few = credibility.activity_analysis(as_reviews(burst[:4]))
    assert not few["bursts"] and few["notes"]                         # too few dated reviews to judge


def test_review_output_is_per_store_and_marks_unavailable_sources():
    page = lambda store, url, reviews, **kw: {"store": store, "url": url, "title": "Sony WH-1000XM5 Headphones (Silver)",
                                             "brand": "Sony", "model": "WH-1000XM5", "price": 24990,
                                             "specs": {"Colour": "Silver"}, "reviews": reviews, **kw}
    a = client.post("/api/match", json=page("x", "https://www.amazon.in/dp/B0REVIEW01",
                                            [{"rating": 5, "text": x["text"], "date": x["date"], "verified": x["verified"]}
                                             for x in DATA["reviews"][:6]])).json()
    client.post("/api/match", json=page("x", "https://www.reliancedigital.in/product/sony-xm5-silver-abc123", [], rating_count=30))
    r = client.get(f"/api/products/{a['product_id']}/reviews").json()
    stores = {s["store"]: s for s in r["stores"]}
    assert stores["amazon.in"]["review_count"] == 6 and stores["amazon.in"]["availability"] is None
    assert "unavailable" in stores["reliancedigital.in"]["availability"] and "30 ratings" in stores["reliancedigital.in"]["availability"]
    assert all(x["store"] == "amazon.in" for x in stores["amazon.in"]["positive"])
    assert "not proof" in r["disclaimer"]
