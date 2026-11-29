from types import SimpleNamespace as R

from app.services import matching
from app.services.ingest import parse_date
from app.services.signals import review_signals


def key(title, brand=None, model=None):
    return matching.key_for(title, brand, model)


def test_same_model_matches_across_different_titles():
    a = key("Sonix Pulse 300 Wireless Bluetooth Headphones (SP-300), Black", "Sonix", "SP-300")
    b = key("SONIX Pulse300 Over Ear Headphone SP300 with 40H Battery", "Sonix", "SP300")
    assert matching.similarity(a, b) >= matching.SAME


def test_different_models_do_not_match():
    a = key("Sonix Pulse 300 Headphones", "Sonix", "SP-300")
    b = key("Sonix Pulse 500 Headphones", "Sonix", "SP-500")
    assert matching.similarity(a, b) < matching.MAYBE


def test_model_in_title_is_used_when_no_model_field():
    a = key("boAt Rockerz 450 Bluetooth Headphones")
    b = key("Boat Rockerz 450 Wireless On Ear Headphone with Mic")
    assert matching.similarity(a, b) >= matching.SAME


def test_category_detection():
    assert matching.detect_category("FitBeat Run 2 Sports Earbuds") == "headphones"
    assert matching.detect_category("Steel water bottle 1L") == "general"


def test_parse_date_formats():
    assert parse_date("2026-03-12") == "2026-03-12"
    assert parse_date("Reviewed in India on 12 March 2026") == "2026-03-12"
    assert parse_date("nonsense") is None


def test_signals_flag_burst_and_duplicates():
    good = [R(rating=4, text=f"Solid product number {i}, battery is fine and sound is clear.",
              review_date=f"2026-0{1 + i % 8}-1{i % 9}") for i in range(10)]
    burst = [R(rating=5, text="Super product, must buy!", review_date="2026-11-19") for _ in range(8)]
    types = {s["type"] for s in review_signals(good + burst)}
    assert {"burst", "duplicates", "short_five_star"} <= types


def test_signals_quiet_for_normal_reviews():
    texts = ["Comfortable for long trips and the battery lasts all week.",
             "Bass is weak but the price is fair for what you get.",
             "Mic quality on calls is clear, colleagues hear me fine.",
             "Cushions got warm after two hours, otherwise decent.",
             "Pairing with my laptop took a few tries the first time.",
             "Sound is balanced, vocals come through nicely on podcasts.",
             "Folded design fits well in my backpack side pocket.",
             "Stopped charging after a month, replacement was quick though.",
             "Good noise isolation on the metro during rush hour.",
             "The app is clunky but the equaliser presets help a lot.",
             "Lightweight, I forget I am wearing them at my desk.",
             "Build feels solid, hinge has no creaks after six months."]
    normal = [R(rating=2 + i % 4, text=t, review_date=f"2026-{1 + i % 11:02d}-{10 + i % 15}")
              for i, t in enumerate(texts)]
    assert review_signals(normal) == []
