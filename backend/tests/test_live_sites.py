"""Any-website support: store ids, web-search parsing and the discover endpoint."""
from fastapi.testclient import TestClient

from app.main import app
from app.services import sources
from app.services.web_search import parse_results

client = TestClient(app)


def test_store_id_from_any_url():
    assert sources.store_id_from_url("https://www.amazon.in/dp/B0ABC12345") == "amazon.in"
    assert sources.store_id_from_url("https://dl.flipkart.com/p/itm123") == "flipkart.com"
    assert sources.store_id_from_url("https://shop.example.co.in/x") == "shop.example.co.in"
    assert sources.store_name("croma.com") == "Croma"
    assert sources.store_name("mystore.in") == "Mystore"


def test_search_links_skip_current_store():
    links = sources.search_links("boAt Rockerz 450", exclude={"amazon.in"})
    stores = [l["store"] for l in links]
    assert "amazon.in" not in stores and "flipkart.com" in stores
    assert all(l["url"].startswith("https://") for l in links)


def test_parse_results_keeps_only_complete_offers():
    text = '''Here you go:
```json
[{"store": "Croma", "title": "boAt Rockerz 450", "price": "1,799", "url": "https://www.croma.com/p/123"},
 {"store": "Flipkart", "title": "boAt Rockerz 450", "price": null, "url": "https://www.flipkart.com/p/1"},
 {"store": "Google", "price": 1500, "url": "https://www.google.com/shopping/x"},
 {"store": "Croma again", "price": 1700, "url": "https://www.croma.com/p/999"},
 {"store": "Here", "price": 1900, "url": "https://www.amazon.in/dp/X"}]
```'''
    offers = parse_results(text, "boAt Rockerz 450", exclude_url="https://www.amazon.in/dp/X")
    assert [(o.store, o.price) for o in offers] == [("croma.com", 1799.0)]


def test_parse_results_handles_garbage():
    assert parse_results("no json here", "x", "") == []
    assert parse_results("[not valid json", "x", "") == []


def live_page(url, title, price, model=None):
    return {"store": "whatever", "url": url, "title": title, "brand": "Boat", "model": model,
            "price": price, "reviews": [{"rating": 5, "text": "Great sound and long battery."}]}


def test_live_store_page_and_discover_without_search_key():
    r = client.post("/api/match", json=live_page("https://www.amazon.in/dp/B0TEST0001",
                                                 "boAt Rockerz 450 Bluetooth On Ear Headphones", 1499, "Rockerz 450"))
    assert r.status_code == 200, r.text
    m = r.json()
    assert m["stores"] == 1 and m["here_total"] == 1499 and not m["demo"]
    d = client.post(f"/api/products/{m['product_id']}/discover", params={"listing_id": m["listing_id"]}).json()
    assert d["status"] == "not_configured"  # LLM is disabled in tests
    assert d["search_links"] and all(l["store"] != "amazon.in" for l in d["search_links"])


def test_visiting_second_store_joins_comparison():
    a = client.post("/api/match", json=live_page("https://www.amazon.in/dp/B0TEST0002",
                                                 "Sonic Wave X200 Earbuds", 1999, "SWX200")).json()
    b = client.post("/api/match", json=live_page("https://www.flipkart.com/sonic-wave/p/itm222",
                                                 "Sonic Wave X200 Wireless Earbuds with Mic", 1799, "SWX-200")).json()
    assert a["product_id"] == b["product_id"]
    assert b["stores"] == 2 and b["lowest"]["store_name"] == "Flipkart" and b["saving"] == 0
    a2 = client.post("/api/match", json=live_page("https://www.amazon.in/dp/B0TEST0002",
                                                  "Sonic Wave X200 Earbuds", 1999, "SWX200")).json()
    assert a2["saving"] == 200


def test_demo_discover_reports_demo():
    item = next(i for i in sources.demo_listings() if i["slug"] == "sonix-pulse-300")
    m = client.post("/api/match", json=sources.to_product_in(item).model_dump()).json()
    d = client.post(f"/api/products/{m['product_id']}/discover", params={"listing_id": m["listing_id"]}).json()
    assert d["status"] == "demo" and d["stores"] == 2


def test_slug_model_and_odd_brand_still_match():
    from app.services import matching
    shop = matching.key_for("boAt Rockerz Plus 450 ANC | Wireless Headphones with 40dB ANC, 80H Playback",
                            "boAtlifestylein", "boat-rockerz-plus-450-anc")
    amazon = matching.key_for("boAt Rockerz Plus 450 ANC Wireless On Ear Headphones, 80H Playback", "boAt", None)
    other = matching.key_for("boAt Rockerz 550 Wireless Headphones", "boAt", None)
    assert shop["model"] is None
    assert matching.similarity(shop, amazon) >= matching.SAME
    assert matching.similarity(shop, other) < matching.SAME
    assert matching.norm_model("SP-300") == "sp300" and matching.norm_model("Rockerz 450") == "rockerz450"


def test_search_name_is_short():
    assert sources.search_name("boAt Rockerz Plus 450 ANC | Wireless Headphones with 40dB ANC") == "boAt Rockerz Plus 450 ANC"
    assert sources.search_name("Sonix Pulse 300 Wireless Bluetooth Headphones (SP-300), Black") == "Sonix Pulse 300 Wireless Bluetooth Headphones"


def test_search_results_page_adds_candidates():
    page = {"store": "x", "url": "https://www.amazon.in/s?k=laptop", "query": "laptop for video editing", "items": [
        {"url": "https://www.amazon.in/dp/LAP0000001", "title": "ASUS Vivobook 16, Intel Core i5 13th Gen, 16GB RAM, 512GB SSD", "price": 54990, "list_price": 72990, "rating": 4.1},
        {"url": "https://www.amazon.in/dp/LAP0000002", "title": "Lenovo LOQ Gaming, Ryzen 7, RTX 4060, 16GB, 1TB SSD, 144Hz", "price": 89990, "rating": 4.3},
        {"url": "https://www.amazon.in/dp/LAP0000003", "title": "HP 15s Celeron N4500 8GB 256GB SSD", "price": 25990},
    ]}
    r = client.post("/api/search-page", json=page).json()
    assert r["added"] == 3 and r["category"] == "laptops"
    lap = client.post("/api/match", json=live_page("https://www.amazon.in/dp/LAP0000002",
                                                   "Lenovo LOQ Gaming, Ryzen 7, RTX 4060, 16GB, 1TB SSD, 144Hz", 89990)).json()
    qs = client.get(f"/api/products/{lap['product_id']}/questions").json()
    assert qs["category"] == "laptops"
    use = next(q for q in qs["questions"] if q["id"] == "use")
    editing = next(o["label"] for o in use["options"] if "video editing" in o["label"].lower())
    res = client.post("/api/recommend", json={"product_id": lap["product_id"], "answers": {
        "use": editing, "budget": "No fixed limit"}}).json()
    assert res["products_compared"] >= 3
    best = res["verdicts"]["best_overall"]["title"]
    assert "RTX 4060" in best, best  # dedicated GPU + Ryzen 7 for video editing
    nr = " ".join(v["title"] for v in res["verdicts"]["not_recommended"])
    assert "Celeron" in nr
