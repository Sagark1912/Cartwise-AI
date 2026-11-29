"""Phase 1: local SQLite storage, migrations, persistence, backups, optional Supabase."""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect, text

from app import config
from app.db import Base
from app.migrations import MIGRATIONS, migrate, schema_version

BACKEND = Path(__file__).resolve().parent.parent
NEW_TABLES = {"canonical_products", "product_variants", "product_identifiers", "marketplace_listings",
              "listing_variant_matches", "price_observations", "historical_price_records", "history_fetches",
              "reviews", "review_assessments", "review_similarity_groups", "sessions", "recommendations",
              "jobs", "api_usage", "ai_cache"}


def fresh_engine(path: Path):
    for f in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        if f.exists():
            f.unlink()
    return create_engine(f"sqlite:///{path.as_posix()}")


def test_fresh_database_has_all_tables(tmp_path):
    eng = fresh_engine(tmp_path / "fresh.db")
    migrate(eng, Base)
    assert NEW_TABLES <= set(inspect(eng).get_table_names())
    assert schema_version(eng) == len(MIGRATIONS)
    migrate(eng, Base)                      # running again changes nothing
    assert schema_version(eng) == len(MIGRATIONS)


def test_legacy_database_is_upgraded_without_data_loss(tmp_path):
    path = tmp_path / "legacy.db"
    con = sqlite3.connect(path)
    con.executescript("""
      CREATE TABLE products (id INTEGER PRIMARY KEY, title TEXT, title_norm TEXT, brand TEXT, model TEXT, category TEXT, created_at TEXT);
      CREATE TABLE listings (id INTEGER PRIMARY KEY, product_id INTEGER REFERENCES products(id), store TEXT, url TEXT UNIQUE,
                             title TEXT, price REAL, currency TEXT NOT NULL, delivery_fee REAL NOT NULL, delivery_days INTEGER, seller TEXT,
                             seller_rating REAL, rating REAL, rating_count INTEGER, image TEXT, updated_at TEXT);
      CREATE TABLE price_snapshots (id INTEGER PRIMARY KEY, listing_id INTEGER REFERENCES listings(id), price REAL, captured_at TEXT, source TEXT);
      CREATE TABLE reviews (id INTEGER PRIMARY KEY, listing_id INTEGER REFERENCES listings(id), rating INTEGER, text TEXT,
                            review_date TEXT, helpful INTEGER NOT NULL, author TEXT);
      INSERT INTO products VALUES (1, 'Old Phone X1', 'old phone x1', 'old', 'x1', 'phones', '2026-11-01');
      INSERT INTO listings VALUES (1, 1, 'amazon.in', 'https://www.amazon.in/dp/OLD0000001', 'Old Phone X1', 9999, 'INR', 0, 3, 'S', 4.5, 4.2, 10, NULL, '2026-11-01');
      INSERT INTO price_snapshots VALUES (1, 1, 9999, '2026-11-01 10:00:00', 'page');
      INSERT INTO price_snapshots VALUES (2, 1, 9999, '2026-11-01 10:00:00', 'page');   -- exact duplicate
      INSERT INTO price_snapshots VALUES (3, 1, 9499, '2026-11-05 10:00:00', 'page');
      INSERT INTO reviews VALUES (1, 1, 5, 'Battery lasts two days.', '2026-10-01', 3, 'Asha');
    """)
    con.commit(); con.close()
    eng = create_engine(f"sqlite:///{path.as_posix()}")
    migrate(eng, Base)
    tables = set(inspect(eng).get_table_names())
    assert {"product_variants", "marketplace_listings", "price_observations"} <= tables
    assert not {"products", "listings", "price_snapshots"} & tables
    with eng.begin() as c:
        assert c.execute(text("SELECT title FROM product_variants")).scalar() == "Old Phone X1"
        assert c.execute(text("SELECT COUNT(*) FROM price_observations")).scalar() == 2   # duplicate removed
        assert c.execute(text("SELECT review_key FROM reviews")).scalar()               # backfilled
        assert c.execute(text("SELECT match_confidence FROM marketplace_listings")).scalar() == "probable"
        # old NOT NULL rules are relaxed: "shipping not shown" can be stored as empty
        c.execute(text("INSERT INTO marketplace_listings (product_id, store, url, title, currency, delivery_fee, origin, updated_at) "
                       "VALUES (1, 'croma.com', 'https://www.croma.com/x/p/1', 'Old Phone X1', 'INR', NULL, 'page', '2026-11-29')"))
        c.execute(text("INSERT INTO reviews (listing_id, rating, text, helpful) VALUES (1, 4, 'ok', NULL)"))
        assert c.execute(text("SELECT COUNT(*) FROM price_observations")).scalar() == 2   # data kept through the rebuild


def test_data_survives_restart(tmp_path):
    path = tmp_path / "persist.db"
    eng = fresh_engine(path)
    migrate(eng, Base)
    with eng.begin() as c:
        c.execute(text("INSERT INTO canonical_products (brand, family, category, created_at) VALUES ('sony', 'wh 1000xm5', 'headphones', '2026-11-29 10:00:00')"))
    eng.dispose()
    eng2 = create_engine(f"sqlite:///{path.as_posix()}")     # "restart"
    migrate(eng2, Base)
    with eng2.begin() as c:
        assert c.execute(text("SELECT family FROM canonical_products")).scalar() == "wh 1000xm5"


def test_backup_creates_a_copy(monkeypatch, tmp_path):
    from app import backup as b
    db = tmp_path / "b.db"
    sqlite3.connect(db).execute("CREATE TABLE t (x INT)").connection.commit()
    monkeypatch.setattr(config, "SQLITE_DB_PATH", db)
    monkeypatch.setattr(config, "BACKUP_DIR", tmp_path / "backups")
    out = b.backup("test")
    assert out and Path(out).exists()


def run_config(env_extra: dict) -> str:
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "SQLITE_DB_PATH")}
    env.update(env_extra)
    code = "from app import config; print(config.DATABASE_URL)"
    return subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=env, capture_output=True, text=True).stdout.strip()


def test_supabase_is_optional():
    # default: local SQLite in backend/data
    assert run_config({"DATABASE_PROVIDER": "sqlite"}).endswith("backend/data/cartwise.db")
    # asking for Supabase without a connection string falls back to SQLite instead of failing
    assert run_config({"DATABASE_PROVIDER": "supabase", "SUPABASE_DB_URL": ""}).startswith("sqlite:///")
    assert run_config({"DATABASE_PROVIDER": "supabase", "SUPABASE_DB_URL": "postgresql://u:p@h:5432/db"}).startswith("postgresql+psycopg://")
