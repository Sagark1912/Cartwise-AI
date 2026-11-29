"""End-to-end API flow on the demo store: match -> prices -> reviews -> questions -> recommend."""
from fastapi.testclient import TestClient

from app.main import app
from app.services import sources

client = TestClient(app)


def demo_page(slug: str) -> dict:
    item = next(i for i in sources.demo_listings() if i["slug"] == slug)
    return sources.to_product_in(item).model_dump()


def open_page(slug="sonix-pulse-300") -> int:
    r = client.post("/api/match", json=demo_page(slug))
    assert r.status_code == 200, r.text
    return r.json()["product_id"]


def test_health():
    assert client.get("/api/health").json()["ok"] is True


def test_match_groups_same_product_from_both_stores():
    pid = open_page()
    data = client.get(f"/api/products/{pid}/prices").json()
    assert {o["store"] for o in data["offers"]} == {"shopkart-demo", "buybazaar-demo"}
    assert sum(o["is_lowest"] for o in data["offers"]) == 1
    for h in data["history"]:
        assert h["observations"] >= 30 and h["source"] == "demo"
        assert all(r["source_label"].startswith("Demo sample data") for r in h["records"][:-1])


def test_opening_twice_does_not_duplicate():
    a, b = open_page(), open_page()
    assert a == b
    assert len(client.get(f"/api/products/{a}/prices").json()["offers"]) == 2


def test_review_credibility_groups():
    pid = open_page("fitbeat-fbr2-earbuds")
    data = client.get(f"/api/products/{pid}/reviews").json()
    assert data["total"] == sum(data["counts"].values())
    assert data["counts"]["suspicious"] >= 5, "the planted burst of near-identical 5-star reviews"
    for r in data["groups"]["suspicious"]:
        assert r["reasons"] and r["store_name"] and r["text"]
    assert all(r["credibility"] != "suspicious" for r in data["positive"] + data["negative"])
    assert len(data["positive"]) <= 5 and len(data["negative"]) <= 5
    assert "Verified-purchase status (not shown on the pages read)" in data["unavailable_signals"]


def questions(pid):
    return client.get(f"/api/products/{pid}/questions").json()


def test_questions_are_category_specific_with_real_budget():
    pid = open_page()
    qs = questions(pid)
    assert qs["category"] == "headphones"
    texts = " ".join(q["text"] for q in qs["questions"]).lower()
    assert "microphone" in texts and "wired or wireless" in texts
    # no demo product mentions ANC, so it is never asked as a must-have
    assert not any(o.get("require", {}).get("anc") for q in qs["questions"] for o in q["options"])
    assert qs["skippable"] and 4 <= len(qs["questions"]) <= 8
    budget = qs["questions"][-1]
    assert budget["id"] == "budget" and budget["options"][-1]["label"] == "No fixed limit"


def answer(qs, **picks):
    out = {}
    for q in qs["questions"]:
        word = picks.get(q["id"])
        if word is None:
            continue
        if isinstance(word, int):
            out[q["id"]] = q["options"][word]["label"]
        else:
            out[q["id"]] = next(o["label"] for o in q["options"] if word.lower() in o["label"].lower())
    return out


def recommend(pid, answers):
    r = client.post("/api/recommend", json={"product_id": pid, "answers": answers})
    assert r.status_code == 200, r.text
    return r.json()


def test_same_product_different_people_different_recommendations():
    pid = open_page()
    qs = questions(pid)
    student = recommend(pid, answer(qs, use="travel", connection="wireless only", anc="not needed",
                                    mic="not important", hours="more than", priority="value", budget=0))
    audiophile = recommend(pid, answer(qs, use="music", connection="no pref", anc="nice", mic="not important",
                                       hours="1–3", priority="sound", budget="no fixed"))
    athlete = recommend(pid, answer(qs, use="gym", connection="no pref", anc="not needed", mic="not important",
                                    hours="under", priority="comfort", budget=1))
    picks = [r["verdicts"]["best_overall"]["title"].lower() for r in (student, audiophile, athlete)]
    assert "sonix" in picks[0] and "aurora" in picks[1] and "fitbeat" in picks[2]
    # the student wanted value: the cheaper store for the same product
    assert student["verdicts"]["best_overall"]["best_price"] == 1898
    # the over-budget Aurora is not recommended for the student, with a price reason
    nr = {v["title"].lower(): v for v in student["verdicts"]["not_recommended"]}
    aurora = next(v for t, v in nr.items() if "aurora" in t)
    assert any(r["kind"] == "price" and "over your budget" in r["text"] for r in aurora["reasons"])
    for res in (student, audiophile, athlete):
        best = res["verdicts"]["best_overall"]
        assert best["reasons"] and all(r["kind"] in {"spec", "reviews", "price", "analysis"} for r in best["reasons"])
        ex = res["explanation"]
        assert ex["source"] == "rules"  # AI is off in tests
        assert set(ex["best"]) >= {"why_suitable", "advantages", "disadvantages", "recurring_complaints",
                                   "price_assessment", "better_alternative", "before_buying"}


def test_research_bundle_lists_sources():
    pid = open_page()
    data = client.get(f"/api/products/{pid}/research").json()
    assert data["product"]["category"] == "headphones"
    assert {p["store"] for p in data["platforms"]["checked"]} == {"shopkart-demo", "buybazaar-demo"}
    assert data["advice"] is not None  # saved from the recommendation tests


def test_questions_change_with_category_and_skips_are_allowed():
    head = questions(open_page())
    lap = client.post("/api/match", json={"store": "x", "url": "https://www.amazon.in/dp/QLAPTOP001", "brand": "HP",
                                          "title": "HP Victus Gaming Laptop Ryzen 5 RTX 3050 16GB RAM 512GB SSD", "price": 58990}).json()
    laptop = questions(lap["product_id"])
    assert laptop["category"] == "laptops"
    lt = " ".join(q["text"] for q in laptop["questions"]).lower()
    assert "laptop" in lt and "battery" in lt
    assert {q["text"] for q in head["questions"]} != {q["text"] for q in laptop["questions"]}
    # skipping every question still gives a recommendation (based on evidence + base weights)
    r = client.post("/api/recommend", json={"product_id": lap["product_id"], "answers": {q["id"]: "__skip__" for q in laptop["questions"]}})
    assert r.status_code == 200 and r.json()["verdicts"]["best_overall"]


def test_demo_products_never_mix_with_real_ones():
    open_page()   # demo headphones exist
    real = client.post("/api/match", json={"store": "x", "url": "https://www.croma.com/real-headphones/p/777001",
                                           "title": "Realbrand RB-77 Wireless Headphones", "brand": "Realbrand",
                                           "model": "RB-77", "price": 3999}).json()
    res = client.post("/api/recommend", json={"product_id": real["product_id"], "answers": {}}).json()
    titles = [v["title"] for v in [res["verdicts"]["best_overall"], res["verdicts"]["best_budget"],
                                   res["verdicts"]["best_alternative"], *res["verdicts"]["not_recommended"]] if v]
    assert not any(t.lower().startswith(("sonix", "aurora", "fitbeat")) for t in titles), titles
