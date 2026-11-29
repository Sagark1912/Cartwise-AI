"""Phase 2: exact product / variant identification, checked against a hand-labelled dataset."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import Listing, ListingVariantMatch, SessionLocal
from app.main import app
from app.services.attributes import attributes_from

client = TestClient(app)
CASES = json.loads((Path(__file__).parent / "data" / "matching_cases.json").read_text(encoding="utf-8"))
RANK = {"uncertain": 1, "probable": 2, "exact": 3, "reference": 4}


def post(item: dict) -> dict:
    body = {"store": "x", "price": 1000, **item}
    r = client.post("/api/match", json=body)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_matching_case(case):
    a, b = post(case["a"]), post(case["b"])
    with SessionLocal() as db:
        lb = db.scalar(select(Listing).where(Listing.url == case["b"]["url"]))
        conf = lb.match_confidence
        why = [m.reasons for m in db.scalars(select(ListingVariantMatch).where(ListingVariantMatch.listing_id == lb.id))]
    if case["expect"] == "same":
        assert a["product_id"] == b["product_id"], f"should match: {why}"
        assert RANK[conf] >= RANK[case["min_conf"]], (conf, why)
        if "max_conf" in case:
            assert RANK[conf] <= RANK[case["max_conf"]], (conf, why)
    else:
        assert a["product_id"] != b["product_id"], f"wrongly merged ({conf}): {why}"


def test_missing_attributes_stay_unknown():
    attrs = attributes_from("Lenovo IdeaPad Slim 3 16GB Laptop", {}, "laptops")
    assert "ram_gb" not in attrs and "storage_gb" not in attrs     # a lone "16GB" is ambiguous


def test_attribute_reading():
    a = attributes_from("Samsung Galaxy M35 5G (Thunder Grey, 8GB RAM, 128GB Storage)", {}, "phones")
    assert a["ram_gb"] == 8 and a["storage_gb"] == 128
    b = attributes_from("Dell 14 Laptop", {"RAM Size": "16 GB", "Hard Disk Size": "1 TB", "Colour": "Platinum Silver"}, "laptops")
    assert b["ram_gb"] == 16 and b["storage_gb"] == 1024 and b["colour"] == "platinum silver"


def test_uncertain_candidates_are_kept_separately():
    post({"url": "https://www.amazon.in/dp/MT00000099", "title": "Boult Audio Z40 Ultra True Wireless Earbuds, Black", "brand": "Boult"})
    r = post({"url": "https://www.flipkart.com/boult-z40/p/itm099?pid=MT99", "title": "Boult Audio Z40 Earbuds Black with ENC Mic", "brand": "Boult"})
    # "Ultra" edition on one side only: not merged into the comparison
    assert r["stores"] == 1


def test_real_sony_xm5_listings_across_four_stores():
    """Real fields read from Amazon.in, Flipkart, Croma and Reliance Digital (see data/sony_xm5_real.json)."""
    real = json.loads((Path(__file__).parent / "data" / "sony_xm5_real.json").read_text(encoding="utf-8"))
    res = {it["key"]: post({k: v for k, v in it.items() if k != "key"}) for it in real["listings"]}
    # Croma Black and Reliance Digital Black: same model number and colour -> the same variant
    assert res["croma_black"]["product_id"] == res["rd_black"]["product_id"]
    with SessionLocal() as db:
        rd = db.scalar(select(Listing).where(Listing.url.like("%l88xiz%")))
        assert rd.match_confidence == "exact"
        fk = db.scalar(select(Listing).where(Listing.url.like("%itm7f07dcc%")))
        fk_matches = db.scalars(select(ListingVariantMatch).where(ListingVariantMatch.listing_id == fk.id)).all()
    # Amazon's Midnight Blue is a different colour variant (same model WH1000XM5 despite the /LMIN suffix)
    assert res["amazon_blue"]["product_id"] != res["croma_black"]["product_id"]
    # The XM6 is a different model entirely
    assert res["croma_xm6"]["product_id"] != res["croma_black"]["product_id"]
    # Flipkart's title doesn't state the colour and two colour variants exist: kept uncertain, not merged
    assert res["flipkart_unknown_colour"]["product_id"] not in (res["croma_black"]["product_id"], res["amazon_blue"]["product_id"])
    assert any(m.confidence == "uncertain" for m in fk_matches)
