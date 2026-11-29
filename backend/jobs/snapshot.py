"""Scheduled price tracking, so history builds up even when nobody opens the page.

Runs inside the backend every PRICE_CHECK_HOURS (6-24, default 12) when PRICE_TRACKING=1, or by hand:
    cd backend && .venv\\Scripts\\python -m jobs.snapshot

Only permitted sources are used:
  * Amazon listings: AIPriceHistory (official API, needs AIPRICEHISTORY_API_KEY), imported as provider history
  * demo stores: the demo catalog
  * other stores: skipped (no approved API); CartWise records their price each time a user opens the page
Each run is recorded in the `jobs` table with its status, attempts and per-listing results.
"""
import logging
import threading
import time
from datetime import datetime, timezone

from sqlalchemy import select

from app import config
from app.db import Job, Listing, PriceSnapshot, SessionLocal, init_db
from app.services import price_history, sources

log = logging.getLogger("cartwise.jobs")
MAX_ATTEMPTS = 3


def check_listing(db, listing: Listing) -> str:
    if sources.is_demo_store(listing.store):
        price = sources.current_price(listing.store, listing.url)
        if price is None:
            return "no_price"
        now = datetime.now(timezone.utc).replace(microsecond=0)
        listing.price = price
        listing.last_checked = now
        db.add(PriceSnapshot(listing_id=listing.id, price=price, captured_at=now, source="job"))
        return "recorded"
    if listing.store.startswith("amazon."):
        return price_history.fetch_for_listing(db, listing)["status"]
    return "skipped_no_permitted_source"


def run() -> dict:
    init_db()
    with SessionLocal() as db:
        job = Job(kind="price_check", status="running", detail={})
        db.add(job)
        db.commit()
        results: dict[str, int] = {}
        failed: list[int] = []
        for listing in db.scalars(select(Listing)):
            for attempt in range(1, MAX_ATTEMPTS + 1):
                try:
                    status = check_listing(db, listing)
                    db.commit()
                    break
                except Exception as e:   # one bad listing must not stop the run
                    db.rollback()
                    log.warning("Price check failed for listing %s (attempt %d): %s", listing.id, attempt, e)
                    status = "error"
                    time.sleep(min(2 ** attempt, 10))
            results[status] = results.get(status, 0) + 1
            if status == "error":
                failed.append(listing.id)
        job.status = "failed" if failed and len(failed) == sum(results.values()) else ("partial" if failed else "ok")
        job.detail = {"results": results, "failed_listing_ids": failed[:50]}
        job.finished_at = datetime.now(timezone.utc)
        db.commit()
        log.info("Price check finished: %s", results)
        return {"status": job.status, **job.detail}


def start_scheduler() -> threading.Thread | None:
    """Background thread inside the server process (enable with PRICE_TRACKING=1)."""
    import os
    if os.getenv("PRICE_TRACKING", "0") != "1":
        return None

    def loop():
        while True:
            try:
                run()
            except Exception:
                log.exception("Scheduled price check crashed; will retry next interval")
            time.sleep(config.PRICE_CHECK_HOURS * 3600)
    t = threading.Thread(target=loop, name="cartwise-price-tracking", daemon=True)
    t.start()
    log.info("Price tracking every %d hours", config.PRICE_CHECK_HOURS)
    return t


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(run())
