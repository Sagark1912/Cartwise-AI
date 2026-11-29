"""AI insights inputs: price history and review themes must reach the AI (and the rules fallback)."""
from app.services.ai_insights import _price_summary, _review_overview


def test_price_summary_reads_history_series():
    offers = [{"store": "amazon.in", "price": 24989.0}]
    history = [{"store": "amazon.in", "series": [
        {"kind": "provider", "source_label": "AIPriceHistory", "coverage": {"level": "full"},
         "stats": {"lowest": 19989.0, "highest": 28999.0, "observations": 6}},
        {"kind": "own", "source_label": "CartWise Records", "coverage": {"level": "unavailable"},
         "stats": {"lowest": 24989.0, "highest": 24989.0, "observations": 1}},
    ]}]
    ps = _price_summary(offers, history)
    assert ps["historical_low"] == 19989.0 and ps["historical_high"] == 28999.0
    assert ps["history_points"] == 6 and ps["history_sources"] == ["AIPriceHistory"]


def test_price_summary_without_history():
    ps = _price_summary([], [{"series": [{"coverage": {"level": "unavailable"}, "stats": {"observations": 0}}]}])
    assert ps["historical_low"] is None and ps["history_points"] == 0 and ps["current_lowest"] is None


def test_review_overview_merges_store_themes():
    rev = {"total": 10, "counts": {"genuine": 7}, "stores": [
        {"themes": {"positive": ["Sound (4 mentions)"], "complaints": ["Fit (2 mentions)"]}},
        {"themes": {"positive": ["Sound (4 mentions)"], "complaints": ["Battery (3 mentions)"]}},
        {"availability": "No reviews read"},
    ]}
    o = _review_overview(rev)
    assert o["genuine_pct"] == 70
    assert o["themes"]["positive"] == ["Sound (4 mentions)"]
    assert o["themes"]["complaints"] == ["Fit (2 mentions)", "Battery (3 mentions)"]


def test_ai_cache_save_survives_a_concurrent_duplicate():
    """Questions and comparison load together and may save the same AI answer at once."""
    from app.db import AICache, SessionLocal, init_db, save_ai_cache
    init_db()
    with SessionLocal() as a, SessionLocal() as b:
        b.add(AICache(key="race-key", kind="questions", value={"from": "b"}))   # b's insert is pending
        save_ai_cache(a, "race-key", "questions", {"from": "a"})                # a saves first
        save_ai_cache(b, "race-key", "questions", {"from": "b"})                # must not raise
    with SessionLocal() as c:
        assert c.get(AICache, "race-key").value == {"from": "a"}
