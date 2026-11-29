"""Same model across stores: model-number tolerance, family grouping, and the Compare 'related' view."""
from fastapi.testclient import TestClient

from app.main import app
from app.services.matching import base_model, model_relation

client = TestClient(app)


def test_model_relation():
    assert model_relation("wh1000xm5", "wh1000xm5") == "same"
    assert model_relation("wh1000xm5", "wh1000xm5b") == "near"      # store colour suffix: needs checking
    assert model_relation("wh1000xm5", "whl000xm5") == "near"       # one letter typo
    assert model_relation("wh1000xm5", "wh1000xm6") == "different"  # another generation
    assert model_relation("rockerz450", "rockerz550") == "different"
    assert model_relation("wh1000xm5", "wh1000xm5pro") == "different"
    assert model_relation(None, "wh1000xm5") == "unknown"


def test_base_model_from_title():
    assert base_model(None, "SONY WH-1000XM5 Wireless Noise Cancellation with AI Noise Reduction, Bluetooth") == "wh1000xm5"
    assert base_model(None, "Sony WH-1000XM5 Headphones, Battery Life 30 Hours-Mid Night Blue") == "wh1000xm5"
    assert base_model(None, "boAt Rockerz 450 Bluetooth Headphones, Upto 15 Hours Playback") == "rockerz450"
    assert base_model("wh1000xm5", "anything") == "wh1000xm5"
    assert base_model(None, "Generic wireless headphones") is None


def _page(store, url, title, price, model=None, specs=None):
    return {"store": store, "url": url, "title": title, "price": price, "currency": "INR", "brand": "Zentro",
            "model": model, "specs": specs or {}}


def test_colours_on_different_stores_are_one_model():
    black = client.post("/api/match", json=_page("croma.com", "https://www.croma.com/zentro-zq-7700/p/1",
                        "Zentro ZQ-7700 Wireless Over-Ear Headphones (Black)", 9990, "ZQ-7700",
                        {"Colour": "Black"})).json()
    blue = client.post("/api/match", json=_page("amazon.in", "https://www.amazon.in/dp/B0ZQ7700BL",
                       "Zentro ZQ7700 Best Noise Cancelling Bluetooth Headphones - Midnight Blue", 9899, "ZQ7700",
                       {"Colour": "Midnight Blue"})).json()
    nocol = client.post("/api/match", json=_page("flipkart.com", "https://www.flipkart.com/zentro-zq-7700/p/itm1",
                        "Zentro ZQ-7700 Bluetooth Headset", 9799)).json()
    other_gen = client.post("/api/match", json=_page("croma.com", "https://www.croma.com/zentro-zq-7800/p/2",
                            "Zentro ZQ-7800 Wireless Over-Ear Headphones (Black)", 14990, "ZQ-7800",
                            {"Colour": "Black"})).json()
    assert black["product_id"] != blue["product_id"]          # different colours stay different variants

    r = client.get(f"/api/products/{black['product_id']}/research").json()
    rel = {o["store"]: o for o in r["related_offers"]}
    assert rel["amazon.in"]["relation"] == "other_variant" and "colour" in rel["amazon.in"]["variant_note"]
    assert "flipkart.com" in rel
    assert all(o["variant_id"] != other_gen["product_id"] for o in r["related_offers"])   # ZQ-7800 is another model
    status = {s["store"]: s["status"] for s in r["stores"]}
    assert status["croma.com"] == "found" and status["amazon.in"] == "related" and status["flipkart.com"] == "related"
    # related listings never count as this variant's offers or lowest price
    assert {o["store"] for o in r["offers"]} == {"croma.com"}
    assert nocol["product_id"] not in (black["product_id"],)


def test_near_model_number_is_not_matched_by_rules():
    a = client.post("/api/match", json=_page("croma.com", "https://www.croma.com/zentro-kx-500/p/3",
                    "Zentro KX500 Speaker", 2990, "KX500")).json()
    b = client.post("/api/match", json=_page("reliancedigital.in", "https://www.reliancedigital.in/zentro-kx500b/p/4",
                    "Zentro KX500B Speaker", 2990, "KX500B")).json()
    assert a["product_id"] != b["product_id"]       # without an AI check it stays a separate, uncertain listing
    r = client.get(f"/api/products/{a['product_id']}/research").json()
    assert any(o["store"] == "reliancedigital.in" for o in r["related_offers"])
