"""Versioned schema migrations (no extra tooling needed).

The database records its schema version in `schema_version`. Each numbered step runs once,
in order, inside a transaction. Before any step runs on an existing SQLite file, a backup is
written to backend/data/backups/. The same steps work on PostgreSQL (Supabase).

Add a new migration by appending a function to MIGRATIONS; never edit an old one.
"""
import hashlib
import logging
import shutil
from pathlib import Path

from sqlalchemy import inspect, text

from . import config

log = logging.getLogger("cartwise.migrations")

LEGACY_RENAMES = [("products", "product_variants"), ("listings", "marketplace_listings"),
                  ("price_snapshots", "price_observations")]


def _tables(conn) -> set[str]:
    return set(inspect(conn).get_table_names())


def _columns(conn, table: str) -> set[str]:
    return {c["name"] for c in inspect(conn).get_columns(table)}


def m1_adopt_legacy_tables(conn, Base) -> None:
    """Rename tables from the first CartWise version to the variant-level names."""
    tables = _tables(conn)
    for old, new in LEGACY_RENAMES:
        if old in tables and new not in tables:
            conn.execute(text(f'ALTER TABLE "{old}" RENAME TO "{new}"'))
            log.info("Renamed table %s -> %s", old, new)


def add_missing_columns(conn, Base) -> None:
    """Add any model column the database doesn't have yet (always nullable, no data loss)."""
    tables = _tables(conn)
    for table in Base.metadata.sorted_tables:
        if table.name not in tables:
            continue
        have = _columns(conn, table.name)
        for col in table.columns:
            if col.name in have:
                continue
            ddl = col.type.compile(dialect=conn.dialect)
            conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ddl}'))
            log.info("Added column %s.%s", table.name, col.name)


def m2_dedupe_and_index(conn, Base) -> None:
    """Remove exact duplicate observations, then enforce uniqueness so they can't come back."""
    conn.execute(text("""
        DELETE FROM price_observations WHERE id NOT IN (
            SELECT MIN(id) FROM price_observations GROUP BY listing_id, captured_at, source)"""))
    conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_observation_idx "
                      "ON price_observations (listing_id, captured_at, source)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_reviews_listing_key ON reviews (listing_id, review_key)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_listings_store_product ON marketplace_listings (store, product_id)"))


def m3_backfill_review_keys(conn, Base) -> None:
    from .services.textnorm import review_key
    rows = conn.execute(text("SELECT id, author, text FROM reviews WHERE review_key IS NULL")).fetchall()
    for rid, author, body in rows:
        conn.execute(text("UPDATE reviews SET review_key = :k WHERE id = :i"),
                     {"k": review_key(author, body or ""), "i": rid})


def m4_existing_listings_confidence(conn, Base) -> None:
    """Listings saved before variant matching existed are marked 'probable' (not re-verified)."""
    conn.execute(text("UPDATE marketplace_listings SET match_confidence = 'probable' WHERE match_confidence IS NULL"))


def m5_relax_legacy_not_null(conn, Base) -> None:
    """Old tables declared some columns NOT NULL (e.g. delivery_fee), but "not shown on the page" must be
    storable as empty. SQLite can't change a column constraint, so such tables are rebuilt (data kept)."""
    from sqlalchemy.schema import CreateIndex, CreateTable
    if conn.dialect.name != "sqlite":
        for table in Base.metadata.sorted_tables:
            for col in table.columns:
                if col.nullable and not col.primary_key:
                    try:
                        conn.execute(text(f'ALTER TABLE "{table.name}" ALTER COLUMN "{col.name}" DROP NOT NULL'))
                    except Exception:
                        pass
        return
    insp = inspect(conn)
    existing = set(insp.get_table_names())
    conn.execute(text("PRAGMA foreign_keys=OFF"))
    for table in Base.metadata.sorted_tables:
        if table.name not in existing:
            continue
        db_cols = {c["name"]: c for c in insp.get_columns(table.name)}
        bad = [c.name for c in table.columns if c.nullable and not c.primary_key
               and c.name in db_cols and not db_cols[c.name]["nullable"]]
        if not bad:
            continue
        tmp = f"{table.name}__new"
        ddl = str(CreateTable(table).compile(dialect=conn.dialect)).replace(f'TABLE {table.name} ', f'TABLE "{tmp}" ', 1)
        ddl = ddl.replace(f"TABLE {table.name}\n", f'TABLE "{tmp}"\n', 1).replace(f'TABLE "{table.name}"', f'TABLE "{tmp}"', 1)
        conn.execute(text(ddl))
        names = [c for c in db_cols if c in table.columns]

        def select_expr(name: str) -> str:
            col = table.columns[name]
            if col.nullable or col.primary_key:
                return f'"{name}"'
            d = col.default.arg if col.default is not None else None
            if callable(d):
                fill = "CURRENT_TIMESTAMP"          # timestamps (utcnow)
            elif isinstance(d, (list, dict)):
                fill = "'[]'" if isinstance(d, list) else "'{}'"
            elif isinstance(d, (int, float)):
                fill = str(d)
            elif isinstance(d, str):
                fill = "'" + d.replace("'", "''") + "'"
            else:
                return f'"{name}"'
            return f'COALESCE("{name}", {fill})'
        cols = ", ".join(f'"{c}"' for c in names)
        conn.execute(text(f'INSERT INTO "{tmp}" ({cols}) SELECT {", ".join(select_expr(c) for c in names)} FROM "{table.name}"'))
        conn.execute(text(f'DROP TABLE "{table.name}"'))
        conn.execute(text(f'ALTER TABLE "{tmp}" RENAME TO "{table.name}"'))
        for idx in table.indexes:
            conn.execute(text(str(CreateIndex(idx).compile(dialect=conn.dialect)).replace("CREATE INDEX", "CREATE INDEX IF NOT EXISTS", 1)
                              .replace("CREATE UNIQUE INDEX", "CREATE UNIQUE INDEX IF NOT EXISTS", 1)))
        log.info("Rebuilt table %s to allow empty values in: %s", table.name, ", ".join(bad))
    conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_observation_idx ON price_observations (listing_id, captured_at, source)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_reviews_listing_key ON reviews (listing_id, review_key)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_listings_store_product ON marketplace_listings (store, product_id)"))
    conn.execute(text("PRAGMA foreign_keys=ON"))


MIGRATIONS = [m1_adopt_legacy_tables, m2_dedupe_and_index, m3_backfill_review_keys, m4_existing_listings_confidence,
              m5_relax_legacy_not_null]


def _adopt_old_sqlite_file() -> None:
    """The first version kept its database at backend/cartwise.db; move it to backend/data/."""
    old = config.BACKEND_DIR / "cartwise.db"
    new = config.SQLITE_DB_PATH
    if config.IS_SQLITE and old.exists() and not new.exists() and new == (config.DATA_DIR / "cartwise.db"):
        new.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(old, new)
        log.info("Copied existing database %s -> %s (the old file is left in place)", old, new)


def _current_version(conn) -> int:
    conn.execute(text("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)"))
    row = conn.execute(text("SELECT MAX(version) FROM schema_version")).scalar()
    return int(row or 0)


def migrate(engine, Base) -> None:
    _adopt_old_sqlite_file()
    with engine.begin() as conn:
        version = _current_version(conn)
        had_tables = bool(_tables(conn) - {"schema_version"})
    target = len(MIGRATIONS)
    if version < target and had_tables and config.IS_SQLITE and Path(config.SQLITE_DB_PATH).exists():
        from .backup import backup
        backup(reason=f"before-migration-v{target}")
    with engine.begin() as conn:
        if version < 1:
            m1_adopt_legacy_tables(conn, Base)
    Base.metadata.create_all(engine)          # new tables
    with engine.begin() as conn:
        add_missing_columns(conn, Base)       # new columns on existing tables (idempotent)
        for i, step in enumerate(MIGRATIONS, start=1):
            if i <= version or i == 1:
                continue
            step(conn, Base)
            log.info("Applied migration %d: %s", i, step.__name__)
        if version < target:
            conn.execute(text("INSERT INTO schema_version (version) VALUES (:v)"), {"v": target})
        if config.IS_POSTGRES:
            # Supabase exposes tables in "public" through its Data API. Row level security with no
            # policies blocks that public access; the backend connects as the owner and is not affected.
            for table in Base.metadata.tables:
                conn.execute(text(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY'))


def schema_version(engine) -> int:
    with engine.begin() as conn:
        return _current_version(conn)


def evidence_hash(*parts) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()
