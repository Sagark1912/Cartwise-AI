"""Database tables (SQLAlchemy).

Local SQLite (backend/data/cartwise.db) is the default and needs no account. The same models
run on Supabase PostgreSQL when DATABASE_PROVIDER=supabase (see config.py), so business logic
never changes between the two.

Product model:
  canonical_products   brand + model family ("Sony WH-1000XM5")
  product_variants     one exact configuration ("... Black" / "16 GB RAM, 1 TB SSD"); prices,
                       history and reviews always attach to a variant, never to the family
  product_identifiers  GTIN/EAN/UPC, MPN, model number, ASIN, Flipkart FSN... per variant
  marketplace_listings one variant sold on one store page
  listing_variant_matches how a listing was matched (exact / probable / uncertain) and why
"""
import logging
from datetime import datetime, timezone

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text,
                        UniqueConstraint, create_engine, event)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from . import config

log = logging.getLogger("cartwise.db")

if config.IS_POSTGRES:
    # prepare_threshold=None keeps psycopg working through Supabase's transaction pooler too.
    _connect_args = {"prepare_threshold": None, "connect_timeout": 10}
else:
    config.SQLITE_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    _connect_args = {"check_same_thread": False, "timeout": 15}
engine = create_engine(config.DATABASE_URL, connect_args=_connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

if config.IS_SQLITE:
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")   # safe concurrent reads while the server writes
        cur.close()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class CanonicalProduct(Base):
    __tablename__ = "canonical_products"
    id: Mapped[int] = mapped_column(primary_key=True)
    brand: Mapped[str | None] = mapped_column(String(120), index=True)
    family: Mapped[str] = mapped_column(String(300))          # normalised family name
    category: Mapped[str] = mapped_column(String(60), default="general")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    variants: Mapped[list["Product"]] = relationship(back_populates="canonical")
    __table_args__ = (UniqueConstraint("brand", "family", name="uq_canonical_brand_family"),)


class Product(Base):
    """One exact product variant (configuration). Kept as `Product` in code for compatibility."""
    __tablename__ = "product_variants"
    id: Mapped[int] = mapped_column(primary_key=True)
    canonical_id: Mapped[int | None] = mapped_column(ForeignKey("canonical_products.id"), index=True)
    title: Mapped[str] = mapped_column(Text)
    title_norm: Mapped[str] = mapped_column(Text)
    brand: Mapped[str | None] = mapped_column(String(120))
    model: Mapped[str | None] = mapped_column(String(120), index=True)
    category: Mapped[str] = mapped_column(String(60), default="general", index=True)
    # {"RAM": {"value": "16 GB", "source": "amazon.in"}, ...}: only what a page actually stated
    specs: Mapped[dict | None] = mapped_column(JSON, default=dict)
    # structured variant attributes, e.g. {"ram_gb": 16, "storage_gb": 512, "colour": "black"}
    attributes: Mapped[dict | None] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    canonical: Mapped[CanonicalProduct | None] = relationship(back_populates="variants")
    listings: Mapped[list["Listing"]] = relationship(back_populates="product")
    identifiers: Mapped[list["ProductIdentifier"]] = relationship(back_populates="variant", cascade="all, delete-orphan")


class ProductIdentifier(Base):
    __tablename__ = "product_identifiers"
    id: Mapped[int] = mapped_column(primary_key=True)
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"), index=True)
    id_type: Mapped[str] = mapped_column(String(20))   # gtin | mpn | model | asin | fsn | sku
    value: Mapped[str] = mapped_column(String(120))
    source: Mapped[str | None] = mapped_column(String(120))
    variant: Mapped[Product] = relationship(back_populates="identifiers")
    __table_args__ = (UniqueConstraint("variant_id", "id_type", "value", name="uq_identifier"),
                      Index("ix_identifier_lookup", "id_type", "value"))


class Listing(Base):
    """One product variant as sold on one store page."""
    __tablename__ = "marketplace_listings"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"), index=True)  # the variant
    store: Mapped[str] = mapped_column(String(60), index=True)
    url: Mapped[str] = mapped_column(String(1000), unique=True)
    title: Mapped[str] = mapped_column(Text)
    retailer_product_id: Mapped[str | None] = mapped_column(String(120))   # ASIN, FSN, SKU...
    price: Mapped[float | None] = mapped_column(Float)
    list_price: Mapped[float | None] = mapped_column(Float)                # MRP / "was" price shown on the page
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    delivery_fee: Mapped[float | None] = mapped_column(Float)              # None = not shown on the page
    delivery_days: Mapped[int | None] = mapped_column(Integer)
    delivery_text: Mapped[str | None] = mapped_column(String(300))
    seller: Mapped[str | None] = mapped_column(String(200))
    seller_rating: Mapped[float | None] = mapped_column(Float)
    rating: Mapped[float | None] = mapped_column(Float)
    rating_count: Mapped[int | None] = mapped_column(Integer)
    image: Mapped[str | None] = mapped_column(String(1000))
    availability: Mapped[str | None] = mapped_column(String(40))           # in_stock | out_of_stock | preorder | unknown
    offers: Mapped[list | None] = mapped_column(JSON, default=list)        # [{"type": "bank", "text": "..."}] as shown
    warranty: Mapped[str | None] = mapped_column(String(300))
    returns_policy: Mapped[str | None] = mapped_column(String(300))
    origin: Mapped[str] = mapped_column(String(10), default="page")        # page | search | web | demo
    match_confidence: Mapped[str | None] = mapped_column(String(12))       # exact | probable | uncertain
    last_checked: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    product: Mapped[Product] = relationship(back_populates="listings")
    reviews: Mapped[list["Review"]] = relationship(back_populates="listing", cascade="all, delete-orphan")
    snapshots: Mapped[list["PriceSnapshot"]] = relationship(
        back_populates="listing", cascade="all, delete-orphan", order_by="PriceSnapshot.captured_at")


class ListingVariantMatch(Base):
    """Every matching decision, including uncertain candidates kept out of the comparison."""
    __tablename__ = "listing_variant_matches"
    id: Mapped[int] = mapped_column(primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("marketplace_listings.id", ondelete="CASCADE"), index=True)
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"), index=True)
    confidence: Mapped[str] = mapped_column(String(12))
    score: Mapped[float] = mapped_column(Float)
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("listing_id", "variant_id", name="uq_listing_variant"),)


class PriceSnapshot(Base):
    """A price CartWise itself observed (product page, search page, scheduled check)."""
    __tablename__ = "price_observations"
    id: Mapped[int] = mapped_column(primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("marketplace_listings.id"), index=True)
    price: Mapped[float] = mapped_column(Float)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    source: Mapped[str] = mapped_column(String(30), default="page")  # page | search | job | web | demo
    listing: Mapped[Listing] = relationship(back_populates="snapshots")
    __table_args__ = (UniqueConstraint("listing_id", "captured_at", "source", name="uq_observation"),)


class HistoricalPriceRecord(Base):
    """Price history imported from a provider (e.g. AIPriceHistory for Amazon). Kept separate
    from CartWise's own observations and always tied to one marketplace + product reference."""
    __tablename__ = "historical_price_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    variant_id: Mapped[int | None] = mapped_column(ForeignKey("product_variants.id"), index=True)
    listing_id: Mapped[int | None] = mapped_column(ForeignKey("marketplace_listings.id"), index=True)
    provider: Mapped[str] = mapped_column(String(40))
    marketplace: Mapped[str] = mapped_column(String(40))
    product_ref: Mapped[str] = mapped_column(String(120))        # e.g. the ASIN
    observed_at: Mapped[str] = mapped_column(String(32))         # date/time as the provider gave it
    price: Mapped[float] = mapped_column(Float)
    currency: Mapped[str | None] = mapped_column(String(8))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("provider", "marketplace", "product_ref", "observed_at", "price", name="uq_hist_record"),
                      Index("ix_hist_lookup", "provider", "marketplace", "product_ref"))


class HistoryFetch(Base):
    """One provider lookup (result summary + status), used for caching and API-usage control."""
    __tablename__ = "history_fetches"
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(40))
    marketplace: Mapped[str] = mapped_column(String(40))
    product_ref: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20))              # found | not_tracked | error | unauthorized | quota
    summary: Mapped[dict | None] = mapped_column(JSON, default=dict)
    message: Mapped[str | None] = mapped_column(Text)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (Index("ix_fetch_lookup", "provider", "marketplace", "product_ref"),)


class Review(Base):
    __tablename__ = "reviews"
    id: Mapped[int] = mapped_column(primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("marketplace_listings.id"), index=True)
    review_key: Mapped[str | None] = mapped_column(String(64), index=True)   # hash of author + normalised text
    rating: Mapped[int | None] = mapped_column(Integer)
    title: Mapped[str | None] = mapped_column(String(300))
    text: Mapped[str] = mapped_column(Text, default="")
    review_date: Mapped[str | None] = mapped_column(String(10))  # ISO yyyy-mm-dd
    helpful: Mapped[int | None] = mapped_column(Integer)
    author: Mapped[str | None] = mapped_column(String(120))
    verified: Mapped[bool | None] = mapped_column(Boolean)              # "Verified Purchase" badge, if the page shows it
    reviewer_reviews: Mapped[int | None] = mapped_column(Integer)       # reviewer's total reviews, if the page shows it
    variant_text: Mapped[str | None] = mapped_column(String(200))       # e.g. "Colour: Black" as shown on the review
    source_url: Mapped[str | None] = mapped_column(String(1000))
    collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow)
    listing: Mapped[Listing] = relationship(back_populates="reviews")


class ReviewAssessment(Base):
    """Stored credibility result for a review (recomputed when its evidence changes)."""
    __tablename__ = "review_assessments"
    review_id: Mapped[int] = mapped_column(ForeignKey("reviews.id", ondelete="CASCADE"), primary_key=True)
    label: Mapped[str] = mapped_column(String(12))
    score: Mapped[float] = mapped_column(Float)
    signals: Mapped[list] = mapped_column(JSON, default=list)
    similarity_group: Mapped[int | None] = mapped_column(Integer, index=True)
    evidence_hash: Mapped[str] = mapped_column(String(64))
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReviewSimilarityGroup(Base):
    __tablename__ = "review_similarity_groups"
    id: Mapped[int] = mapped_column(primary_key=True)
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))     # exact | normalised | near
    review_ids: Mapped[list] = mapped_column(JSON, default=list)
    platforms: Mapped[list] = mapped_column(JSON, default=list)
    similarity: Mapped[float] = mapped_column(Float)
    assessment: Mapped[str] = mapped_column(String(40))   # copied_wording | shared_terminology | product_description
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AICache(Base):
    """Saved AI answers (questions, spec extraction...) so they aren't paid for twice."""
    __tablename__ = "ai_cache"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(40))
    value: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AdviceSession(Base):
    """One questionnaire (the buyer's answers) and its recommendation."""
    __tablename__ = "sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"))
    answers: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RecommendationRecord(Base):
    """One verdict of a recommendation, with its score breakdown and evidence references."""
    __tablename__ = "recommendations"
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"), index=True)
    verdict: Mapped[str] = mapped_column(String(30))
    score: Mapped[float] = mapped_column(Float)
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Job(Base):
    """Background job runs (price checks, history imports) with status, retries and errors."""
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(20))        # running | ok | partial | failed
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    detail: Mapped[dict | None] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ApiUsage(Base):
    """Calls to paid/limited external APIs, so repeated lookups can be avoided."""
    __tablename__ = "api_usage"
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(40), index=True)
    tool: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(20))
    detail: Mapped[str | None] = mapped_column(Text)
    called_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


def init_db() -> None:
    from .migrations import migrate
    migrate(engine, Base)


def save_ai_cache(db, key: str, kind: str, value: dict) -> None:
    """Store an AI answer and commit. Two requests often produce the same answer at the same time
    (the panel loads questions and the comparison together); whichever saves second just keeps
    the first one's row instead of failing the request."""
    from sqlalchemy.exc import IntegrityError
    try:
        db.merge(AICache(key=key, kind=kind, value=value))   # may autoflush, so it's inside the try
        db.commit()
    except IntegrityError:
        db.rollback()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
