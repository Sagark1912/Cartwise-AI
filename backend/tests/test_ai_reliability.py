"""Phase 6: evidence layer and validated AI output."""
import pytest
from fastapi.testclient import TestClient

from app.db import Product, SessionLocal
from app.main import app
from app.services import ai_guard, llm, sources

client = TestClient(app)

EVIDENCE = {
    "price:1": {"id": "price:1", "field": "listed price", "value": 24990, "status": "verified", "quality": ""},
    "spec:1:RAM": {"id": "spec:1:RAM", "field": "RAM", "value": "16 GB", "status": "verified", "quality": ""},
    "shipping:1": {"id": "shipping:1", "field": "shipping charge", "value": None, "status": "unavailable", "quality": "not shown"},
}


def C(text, ids):
    return ai_guard.Claim(text=text, evidence_ids=ids)


def test_claim_checks():
    assert ai_guard.check_claim(C("It costs ₹24,990 on Amazon.", ["price:1"]), EVIDENCE) == []
    assert ai_guard.check_claim(C("It has 16 GB RAM for multitasking.", ["spec:1:RAM"]), EVIDENCE) == []
    assert ai_guard.check_claim(C("It costs ₹21,990 today.", ["price:1"]), EVIDENCE)               # invented price
    assert ai_guard.check_claim(C("It has 32 GB RAM.", ["spec:1:RAM"]), EVIDENCE)                   # invented spec value
    assert ai_guard.check_claim(C("It runs games at 120 FPS.", ["spec:1:RAM"]), EVIDENCE)           # benchmark claim
    assert ai_guard.check_claim(C("Good choice.", ["spec:9:GPU"]), EVIDENCE)                         # unknown id
    assert ai_guard.check_claim(C("Delivery is free.", ["shipping:1"]), EVIDENCE)                   # unavailable stated as fact
    assert ai_guard.check_claim(C("The shipping charge is not shown, so it is unknown.", ["shipping:1"]), EVIDENCE) == []


def test_validate_drops_bad_claims_and_rejects_bad_core():
    good = {"best": {"why_suitable": {"text": "It fits your need for memory.", "evidence_ids": ["spec:1:RAM"]},
                     "advantages": [{"text": "16 GB RAM.", "evidence_ids": ["spec:1:RAM"]},
                                    {"text": "Will last 10 years.", "evidence_ids": ["spec:1:RAM"]}],
                     "disadvantages": [], "price_assessment": {"text": "₹24,990 is the listed price.", "evidence_ids": ["price:1"]}},
            "verdicts": [{"product_id": 1, "variant_id": 1, "category": "best_overall",
                          "summary": {"text": "Best fit.", "evidence_ids": ["spec:1:RAM"]}},
                         {"product_id": 99, "variant_id": 99, "category": "x", "summary": {"text": "Ghost.", "evidence_ids": ["price:1"]}}]}
    exp, errors = ai_guard.validate(good, EVIDENCE, {1: 1})
    assert exp is not None and len(exp.best.advantages) == 1 and len(exp.verdicts) == 1 and errors
    bad = {**good, "best": {**good["best"], "price_assessment": {"text": "Lowest ever at ₹19,999.", "evidence_ids": ["price:1"]}}}
    assert ai_guard.validate(bad, EVIDENCE, {1: 1})[0] is None
    assert ai_guard.validate({"nonsense": 1}, EVIDENCE, {1: 1})[0] is None


def open_demo(slug="sonix-pulse-300"):
    item = next(i for i in sources.demo_listings() if i["slug"] == slug)
    return client.post("/api/match", json=sources.to_product_in(item).model_dump()).json()["product_id"]


def answers(pid, **picks):
    qs = client.get(f"/api/products/{pid}/questions").json()
    out = {}
    for q in qs["questions"]:
        w = picks.get(q["id"])
        if w is None:
            continue
        out[q["id"]] = q["options"][w]["label"] if isinstance(w, int) else next(o["label"] for o in q["options"] if w.lower() in o["label"].lower())
    return out


def rec(pid, a):
    r = client.post("/api/recommend", json={"product_id": pid, "answers": a})
    assert r.status_code == 200, r.text
    return r.json()


def test_every_reason_cites_existing_evidence_and_real_variants():
    pid = open_demo()
    res = rec(pid, answers(pid, use="music", priority="sound", budget="no fixed"))
    ev_ids = {e["id"] for e in res["evidence"]}
    with SessionLocal() as db:
        real = {p.id for p in db.query(Product).all()}
    blocks = [res["verdicts"]["best_overall"], res["verdicts"]["best_budget"], res["verdicts"]["best_alternative"],
              *res["verdicts"]["not_recommended"]]
    for v in [b for b in blocks if b]:
        assert v["product_id"] in real and v["variant_id"] == v["product_id"]
        for r in v["reasons"]:
            assert r["evidence_ids"] and set(r["evidence_ids"]) <= ev_ids, r
        for row in v["score_breakdown"]:
            assert set(row["evidence_ids"]) <= ev_ids
    assert res["ai_status"] == "ai_off" and "rule-based" in res["ai_status_text"]
    for e in res["evidence"]:
        assert {"id", "value", "source", "status"} <= set(e) and e["status"] in ("verified", "unverified", "conflicting", "unavailable")


def test_missing_specs_stay_unavailable():
    r = client.post("/api/match", json={"store": "x", "url": "https://www.flipkart.com/plain-headset/p/itmNOSPEC?pid=NOSPEC1",
                                        "title": "Plainbrand Q7 Headphones", "brand": "Plainbrand", "price": 999}).json()
    res = rec(r["product_id"], {})
    best = next(v for v in [res["verdicts"]["best_overall"], *res["verdicts"]["not_recommended"]] if v["product_id"] == r["product_id"]) \
        if any(v["product_id"] == r["product_id"] for v in [res["verdicts"]["best_overall"], *res["verdicts"]["not_recommended"]]) else None
    if best is None:   # may not be listed if it isn't a pick; check the evidence directly instead
        with SessionLocal() as db:
            from app.services.recommend import evaluate_product
            e = evaluate_product(db.get(Product, r["product_id"]), "headphones", {}, {}, db)
            assert all(c["score"] is None or c["evidence"] for c in e["criteria"].values())
            assert any(c["score"] is None for c in e["criteria"].values())
        return
    sb = {row["criterion"]: row for row in best["score_breakdown"]}
    assert any(row["score_pct"] is None and row["assessment"] == "unknown" for row in sb.values())


def test_history_evidence_matches_stored_records():
    pid = open_demo()
    res = rec(pid, answers(pid, use="travel", budget="no fixed"))
    best = res["verdicts"]["best_overall"]
    hid = next(i for r in best["reasons"] for i in r["evidence_ids"] if i.startswith("history:"))
    hev = next(e for e in res["evidence"] if e["id"] == hid)
    research = client.get(f"/api/products/{best['product_id']}/research").json()
    listing_id = int(hid.split(":")[1])
    h = next(x for x in research["history"] if x["listing_id"] == listing_id)
    s = next(x for x in h["series"] if x["coverage"]["level"] != "unavailable")
    assert hev["value"]["lowest"] == s["stats"]["lowest"] and hev["value"]["average"] == s["stats"]["average"]


def test_ai_failure_keeps_everything_working(monkeypatch):
    pid = open_demo()
    monkeypatch.setattr(llm, "enabled", lambda: True)
    monkeypatch.setattr(llm, "evidence_explanation", lambda facts, ev, fb=None: None)
    monkeypatch.setattr(llm, "summarise_reviews", lambda *a, **k: None)
    monkeypatch.setattr(llm, "suggest_alternatives", lambda *a, **k: None)
    monkeypatch.setattr(llm, "generate_questions", lambda *a, **k: None)
    res = rec(pid, answers(pid, use="music", budget="no fixed"))
    assert res["ai_status"] == "ai_unavailable" and "temporarily unavailable" in res["ai_status_text"]
    assert res["explanation"]["source"] == "rules" and res["verdicts"]["best_overall"]["reasons"]


def test_ai_output_with_invented_facts_is_rejected(monkeypatch):
    pid = open_demo()
    calls = []

    def fake(facts, ev, feedback=None):
        calls.append(feedback)
        best = facts["verdicts"][0]
        ids = best["reasons"][0]["evidence_ids"]
        return {"best": {"why_suitable": {"text": "Delivers 120 FPS in every game.", "evidence_ids": ids},
                         "advantages": [{"text": "Costs only ₹999.", "evidence_ids": ids}], "disadvantages": [],
                         "price_assessment": {"text": "Lowest price ever at ₹1.", "evidence_ids": ids}}, "verdicts": []}
    monkeypatch.setattr(llm, "enabled", lambda: True)
    monkeypatch.setattr(llm, "evidence_explanation", fake)
    monkeypatch.setattr(llm, "summarise_reviews", lambda *a, **k: None)
    monkeypatch.setattr(llm, "suggest_alternatives", lambda *a, **k: None)
    monkeypatch.setattr(llm, "generate_questions", lambda *a, **k: None)
    res = rec(pid, answers(pid, use="music", budget="no fixed"))
    assert len(calls) == 2 and calls[1]            # regenerated once with the errors listed
    assert res["ai_status"] == "ai_rejected" and res["explanation"]["source"] == "rules"
    assert any("120" in e or "fps" in e.lower() for e in res["ai_validation_errors"])


def test_valid_ai_output_is_accepted(monkeypatch):
    pid = open_demo()

    def fake(facts, ev, feedback=None):
        best = facts["verdicts"][0]
        r0 = best["reasons"][0]
        hist = next(r for r in best["reasons"] if any(i.startswith("history:") for i in r["evidence_ids"]))
        return {"best": {"why_suitable": {"text": "It suits what you said matters most.", "evidence_ids": r0["evidence_ids"]},
                         "advantages": [{"text": r0["text"], "evidence_ids": r0["evidence_ids"]}], "disadvantages": [],
                         "price_assessment": {"text": hist["text"], "evidence_ids": hist["evidence_ids"]}},
                "verdicts": [{"product_id": best["product_id"], "variant_id": best["variant_id"], "category": "best_overall",
                              "summary": {"text": "Best overall fit.", "evidence_ids": r0["evidence_ids"]}}]}
    monkeypatch.setattr(llm, "enabled", lambda: True)
    monkeypatch.setattr(llm, "evidence_explanation", fake)
    monkeypatch.setattr(llm, "summarise_reviews", lambda *a, **k: None)
    monkeypatch.setattr(llm, "suggest_alternatives", lambda *a, **k: None)
    monkeypatch.setattr(llm, "generate_questions", lambda *a, **k: None)
    res = rec(pid, answers(pid, use="music", budget="no fixed"))
    assert res["ai_status"] == "ai_validated", res["ai_validation_errors"]
    assert res["explanation"]["source"] == "ai"


def test_hard_requirement_blocks_best_overall():
    pid = open_demo()
    res = rec(pid, answers(pid, use="gym", connection="wireless only", budget="no fixed"))
    best = res["verdicts"]["best_overall"]
    assert "fitbeat" not in best["title"].lower()     # FitBeat's wireless support couldn't be confirmed
    fit_nr = [v for v in res["verdicts"]["not_recommended"] if "fitbeat" in v["title"].lower()]
    assert fit_nr and any("wireless" in r["text"].lower() for r in fit_nr[0]["reasons"])


def test_best_store_is_not_automatically_the_cheapest():
    pid = open_demo("fitbeat-fbr2-earbuds")
    res = rec(pid, answers(pid, use="gym", budget="no fixed"))
    fb = next(v for v in [res["verdicts"]["best_overall"], res["verdicts"]["best_budget"], res["verdicts"]["best_alternative"]]
              if v and "fitbeat" in v["title"].lower())
    if "purchase_options" in fb:
        opts = fb["purchase_options"]
        assert opts[0]["recommended"] and opts[0]["store"] == "shopkart-demo"   # BuyBazaar is cheaper but 3.6★ seller + suspicious reviews
        assert min(o["comparison_total"] for o in opts) < opts[0]["comparison_total"] and "why" in opts[0]
