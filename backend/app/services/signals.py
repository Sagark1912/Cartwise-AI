"""Suspicious review patterns. These are signals for the shopper to weigh, never proof of fake reviews."""
from collections import Counter
from datetime import date, timedelta

from rapidfuzz import fuzz

MIN_REVIEWS = 8


def review_signals(reviews: list) -> list[dict]:
    """`reviews` are objects with .rating, .text, .review_date (ISO string or None)."""
    n = len(reviews)
    if n < MIN_REVIEWS:
        return []
    out = []

    # 1. Burst: a large share of reviews posted within a 3-day window.
    dates = sorted(date.fromisoformat(r.review_date) for r in reviews if r.review_date)
    if len(dates) >= MIN_REVIEWS:
        best = 0
        for i, d in enumerate(dates):
            j = i
            while j < len(dates) and dates[j] - d <= timedelta(days=2):
                j += 1
            best = max(best, j - i)
        if best >= max(5, 0.3 * len(dates)):
            out.append({"type": "burst",
                        "text": f"{best} of {len(dates)} reviews were posted within 3 days."})

    # 2. Near-identical review text.
    texts = [r.text.lower().strip() for r in reviews if r.text and len(r.text) > 5]
    dupes = 0
    for i, a in enumerate(texts):
        if any(fuzz.ratio(a, b) >= 88 for b in texts[i + 1:]):
            dupes += 1
    if dupes >= 3:
        out.append({"type": "duplicates", "text": f"{dupes + 1} reviews have nearly identical wording."})

    # 3. Many short 5-star reviews with no detail.
    short5 = [r for r in reviews if r.rating == 5 and len((r.text or "").split()) < 6]
    if len(short5) >= max(4, 0.25 * n):
        out.append({"type": "short_five_star",
                    "text": f"{len(short5)} five-star reviews are very short and give no details."})

    # 4. Polarised ratings: almost everything is 5 or 1 star.
    counts = Counter(r.rating for r in reviews if r.rating)
    rated = sum(counts.values())
    if rated >= MIN_REVIEWS and (counts[5] + counts[1]) / rated > 0.9 and counts[1] >= 2:
        out.append({"type": "polarised", "text": "Ratings are almost all 5★ or 1★ with little in between."})
    return out
