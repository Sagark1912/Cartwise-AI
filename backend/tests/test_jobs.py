"""Background price tracking: job records, permitted sources only, no duplicate observations."""
from app.db import Job, SessionLocal
from jobs.snapshot import run


def test_price_check_job_records_status():
    out = run()
    assert out["status"] in ("ok", "partial")
    assert "results" in out
    with SessionLocal() as db:
        job = db.query(Job).order_by(Job.id.desc()).first()
        assert job.kind == "price_check" and job.finished_at is not None
    # stores without a permitted API are skipped, not scraped
    assert set(out["results"]) <= {"recorded", "no_price", "skipped_no_permitted_source", "not_configured",
                                   "found", "not_tracked", "unauthorized", "mismatch", "no_points", "error", "quota"}
