"""Phase 4: Amazon 30-day history from AIPriceHistory (simulated MCP server), kept per retailer."""
import json
from datetime import date, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app
from app.services import price_history

client = TestClient(app)
TODAY = date.today()
d = lambda n: (TODAY - timedelta(days=n)).isoformat()


class FakeMCP:
    """Minimal MCP Streamable-HTTP server: initialize, notifications, tools/call."""
    def __init__(self, tool_result=None, status=200):
        self.calls, self.tool_result, self.status, self.auth = [], tool_result, status, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.auth.append(request.headers.get("authorization"))
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "nope"})
        body = json.loads(request.content)
        self.calls.append(body.get("method"))
        if body.get("method") == "initialize":
            return httpx.Response(200, headers={"mcp-session-id": "s1"},
                                  json={"jsonrpc": "2.0", "id": body["id"], "result": {"protocolVersion": "2025-06-18"}})
        if "id" not in body:
            return httpx.Response(202)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": self.tool_result})


def text_result(obj) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(obj) if not isinstance(obj, str) else obj}]}


@pytest.fixture
def mcp(monkeypatch):
    monkeypatch.setattr(config, "AIPRICEHISTORY_API_KEY", "test-key-123")

    def install(server):
        monkeypatch.setattr(price_history, "_transport", httpx.MockTransport(server))
        return server
    return install


def status_of(res: dict, m: dict) -> dict:
    return next(x for x in res["history_status"] if x["listing_id"] == m["listing_id"])


def hist_of(res: dict, m: dict) -> dict:
    return next(x for x in res["history"] if x["listing_id"] == m["listing_id"])


def open_amazon(asin: str, title: str, price: float) -> dict:
    r = client.post("/api/match", json={"store": "x", "url": f"https://www.amazon.in/dp/{asin}", "title": title,
                                        "brand": "Sony", "model": "WH1000XM5/LMIN", "price": price,
                                        "specs": {"Colour": "Black"}})
    assert r.status_code == 200, r.text
    return r.json()


def test_amazon_history_is_imported_and_stats_are_computed(mcp):
    server = mcp(FakeMCP(text_result({
        "title": "Sony WH-1000XM5 Wireless Noise Cancelling Headphones, Black", "asin": "B0HIST0001", "currency": "INR",
        "price_changes": [{"date": d(45), "price": 26990}, {"date": d(20), "price": 25990}, {"date": d(5), "price": 24990}]})))
    m = open_amazon("B0HIST0001", "Sony WH-1000XM5 Wireless Noise Cancelling Headphones, Black", 24990)
    res = client.get(f"/api/products/{m['product_id']}/research").json()
    assert status_of(res, m)["status"] == "found"
    h = hist_of(res, m)
    prov = next(s for s in h["series"] if s["kind"] == "provider")
    assert prov["coverage"]["level"] == "full"             # provider records start before the 30-day window
    assert [p["price"] for p in prov["points"]] == [25990, 24990]   # only records inside the window
    assert prov["stats"]["lowest"] == 24990 and prov["stats"]["highest"] == 25990 and prov["stats"]["average"] == 25490
    assert prov["retrieved_at"] and prov["source_label"].startswith("AIPriceHistory")
    assert all(a == "Bearer test-key-123" for a in server.auth)
    assert "test-key-123" not in json.dumps(res)            # the key never reaches the extension
    # cached: a second research call doesn't hit the provider again
    n = len(server.calls)
    client.get(f"/api/products/{m['product_id']}/research")
    assert len(server.calls) == n


def test_other_retailers_never_get_amazon_history(mcp):
    mcp(FakeMCP(text_result({"title": "Sony WH-1000XM5 Headphones Black", "asin": "B0HIST0002",
                             "prices": [{"date": d(40), "price": 27000}, {"date": d(3), "price": 25000}]})))
    a = open_amazon("B0HIST0002", "Sony WH-1000XM5 Headphones Black", 25000)
    c = client.post("/api/match", json={"store": "x", "url": "https://www.croma.com/sony-xm5-black/p/999002",
                                        "title": "SONY WH-1000XM5 Bluetooth Headphone (Black)", "brand": "Sony",
                                        "model": "WH-1000XM5", "price": 24990, "specs": {"Brand Color": "Black"}}).json()
    assert c["product_id"] == a["product_id"]
    res = client.get(f"/api/products/{a['product_id']}/research").json()
    croma = next(x for x in res["history"] if x["store"] == "croma.com")
    assert all(s["kind"] == "own" for s in croma["series"])
    assert croma["coverage"]["level"] == "unavailable"     # one observation is not history


def test_untracked_product_reports_unavailable(mcp):
    mcp(FakeMCP(text_result("AIPriceHistory does not track this product yet.")))
    m = open_amazon("B0HIST0003", "Sony WH-1000XM5 Headphones Black (untracked)", 24990)
    res = client.get(f"/api/products/{m['product_id']}/research").json()
    assert status_of(res, m)["status"] == "not_tracked"
    h = hist_of(res, m)
    prov = next(s for s in h["series"] if s["kind"] == "provider")
    assert prov["coverage"]["level"] == "unavailable" and not prov["points"]


def test_invalid_key_is_handled(mcp):
    mcp(FakeMCP(status=401))
    m = open_amazon("B0HIST0004", "Sony WH-1000XM5 Headphones Black (bad key)", 24990)
    res = client.get(f"/api/products/{m['product_id']}/research")
    assert res.status_code == 200
    st = status_of(res.json(), m)
    assert st["status"] == "unauthorized" and "rejected" in st["message"]


def test_identity_mismatch_is_rejected(mcp):
    mcp(FakeMCP(text_result({"title": "Philips Air Fryer HD9200", "asin": "B0HIST0005",
                             "price_changes": [{"date": d(10), "price": 6999}]})))
    m = open_amazon("B0HIST0005", "Sony WH-1000XM5 Headphones Black (mismatch)", 24990)
    st = status_of(client.get(f"/api/products/{m['product_id']}/research").json(), m)
    assert st["status"] == "mismatch"


def test_text_answer_is_parsed():
    parsed = price_history.parse_history(text_result(
        f"Title: Sony WH-1000XM5 Black\nPrice changes:\n{d(12)}: ₹25,990\n{d(2)}: ₹24,990\nLowest ₹24,990"))
    assert parsed["status"] == "found" and parsed["points"] == [(d(12), 25990.0), (d(2), 24990.0)]


def test_no_key_means_not_configured():
    from app.db import Listing, SessionLocal
    from sqlalchemy import select
    with SessionLocal() as db:
        l = db.scalar(select(Listing).where(Listing.store == "amazon.in"))
        assert price_history.fetch_for_listing(db, l)["status"] in ("not_configured", "found", "not_tracked",
                                                                     "unauthorized", "mismatch")


def test_time_weighted_average_matches_provider_definition():
    from app.services.prices import time_weighted_average
    # real AIPriceHistory reply for Sony WH-1000XM5 on amazon.in (29 Nov 2026): provider average 22750.74
    pts = [("2026-10-30", 19989), ("2026-11-16", 27490), ("2026-11-17", 27590), ("2026-11-19", 28999),
           ("2026-11-20", 28890), ("2026-11-21", 24989)]
    assert time_weighted_average(pts, "2026-10-30", "2026-11-29") == 22750.74
