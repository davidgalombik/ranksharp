"""SQLAlchemy models for the trend tracker database."""
from datetime import datetime
from typing import Optional
from sqlalchemy import (
    String, Text, Float, Integer, Boolean, DateTime, JSON, LargeBinary,
    ForeignKey, UniqueConstraint, Index, Enum as SAEnum
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from pgvector.sqlalchemy import Vector
import enum


class Base(DeclarativeBase):
    pass


class ScrapeTier(str, enum.Enum):
    API = "api"
    HTTP = "http"
    BROWSER = "browser"
    # CSV-fed retailer — products arrive via the CSV upload, no scraper.
    # scrape_all_retailers skips these; manual scrape returns 400. (2026-09-14)
    CSV = "csv"


class ScrapeStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"


class TrendStatus(str, enum.Enum):
    RISING = "rising"
    PLATEAU = "plateau"
    DECLINING = "declining"
    NEW = "new"


class Retailer(Base):
    __tablename__ = "retailers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    base_url: Mapped[str] = mapped_column(String(500), nullable=False)
    country: Mapped[str] = mapped_column(String(10), default="US")
    # Market tier this retailer sits in — drives segmented trend runs.
    # 'luxury' (David Jones, Williams Sonoma, Bloomingville, ...) —
    # aspirational signal, leads mainstream diffusion.
    # 'middle' (Anthropologie, West Elm, Pottery Barn, ...) — bridge tier.
    # 'mass' (Walmart, Target, IKEA, Kmart, ...) — mainstream adoption.
    # NULL = unclassified; retailer's products are excluded from segmented
    # trend runs until an operator assigns a tier via the retailer admin UI.
    market_segment: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, index=True)
    tier: Mapped[ScrapeTier] = mapped_column(SAEnum(ScrapeTier), nullable=False)
    adapter_class: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    categories: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    scrape_jobs: Mapped[list["ScrapeJob"]] = relationship(back_populates="retailer")
    products: Mapped[list["Product"]] = relationship(back_populates="retailer")


class ScrapeJob(Base):
    __tablename__ = "scrape_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    retailer_id: Mapped[int] = mapped_column(ForeignKey("retailers.id"), nullable=False)
    status: Mapped[ScrapeStatus] = mapped_column(SAEnum(ScrapeStatus), default=ScrapeStatus.PENDING)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    products_found: Mapped[int] = mapped_column(Integer, default=0)
    products_new: Mapped[int] = mapped_column(Integer, default=0)
    products_updated: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    retailer: Mapped["Retailer"] = relationship(back_populates="scrape_jobs")
    products: Mapped[list["Product"]] = relationship(back_populates="scrape_job")


class Product(Base):
    """Raw scraped product — one row per unique product URL."""
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    retailer_id: Mapped[int] = mapped_column(ForeignKey("retailers.id"), nullable=False)
    scrape_job_id: Mapped[Optional[int]] = mapped_column(ForeignKey("scrape_jobs.id"), nullable=True)

    # Identity
    external_id: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    url: Mapped[str] = mapped_column(String(2000), nullable=False)
    sku: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)

    # Core fields
    name: Mapped[str] = mapped_column(String(1000), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    currency: Mapped[str] = mapped_column(String(5), default="USD")
    category: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    subcategory: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    product_segment: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    brand: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)

    # Images
    image_urls: Mapped[list] = mapped_column(JSON, default=list)
    primary_image_url: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)

    # Raw metadata
    raw_attributes: Mapped[dict] = mapped_column(JSON, default=dict)

    # Scrape timestamps
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_best_seller: Mapped[bool] = mapped_column(Boolean, default=False)
    has_patent: Mapped[bool] = mapped_column(Boolean, default=False)
    is_new: Mapped[bool] = mapped_column(Boolean, default=True)

    # Processing state
    analysis_status: Mapped[ScrapeStatus] = mapped_column(SAEnum(ScrapeStatus), default=ScrapeStatus.PENDING)
    analysed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("retailer_id", "url", name="uq_product_retailer_url"),
        Index("ix_product_retailer_id", "retailer_id"),
        Index("ix_product_analysis_status", "analysis_status"),
        Index("ix_product_is_best_seller", "is_best_seller"),
    )

    retailer: Mapped["Retailer"] = relationship(back_populates="products")
    scrape_job: Mapped[Optional["ScrapeJob"]] = relationship(back_populates="products")
    attributes: Mapped[Optional["ProductAttributes"]] = relationship(back_populates="product", uselist=False)
    trend_examples: Mapped[list["TrendExample"]] = relationship(back_populates="product")
    fragrance_trend_examples: Mapped[list["FragranceTrendExample"]] = relationship(back_populates="product")


class ProductAttributes(Base):
    """AI-enriched product attributes — extracted by vision + NLP models."""
    __tablename__ = "product_attributes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), unique=True, nullable=False)

    # Visual attributes (from vision model)
    colours: Mapped[list] = mapped_column(JSON, default=list)       # ["sage green", "cream", "terracotta"]
    colour_hex: Mapped[list] = mapped_column(JSON, default=list)    # ["#8FA678", "#F5F0E8", ...]
    shape: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    size_descriptor: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    finish: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    style_tags: Mapped[list] = mapped_column(JSON, default=list)    # ["minimalist", "coastal", "rustic"]

    # Text attributes (from NLP model)
    materials: Mapped[list] = mapped_column(JSON, default=list)     # ["ceramic", "linen", "rattan"]
    patterns: Mapped[list] = mapped_column(JSON, default=list)      # ["striped", "floral", "geometric"]
    fragrance: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    season: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    occasion: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    room: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    function_tags: Mapped[list] = mapped_column(JSON, default=list)

    # Embedding (1024-dim semantic embedding from Voyage AI's voyage-3).
    # Powers cross-retailer similarity matching + in-store trend matching.
    embedding: Mapped[Optional[list]] = mapped_column(Vector(1024), nullable=True)

    # Confidence scores
    vision_confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    nlp_confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    product: Mapped["Product"] = relationship(back_populates="attributes")

    __table_args__ = (
        Index("ix_pa_product_id", "product_id"),
    )


class Trend(Base):
    """An identified trend cluster from a given week's analysis run."""
    __tablename__ = "trends"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    week_start: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    # Trend identity
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)  # Claude's explanation

    # Trend classification
    category: Mapped[str] = mapped_column(String(100), nullable=False)  # colour / material / pattern / style / shape
    status: Mapped[TrendStatus] = mapped_column(SAEnum(TrendStatus), default=TrendStatus.NEW)

    # Metrics
    product_count: Mapped[int] = mapped_column(Integer, default=0)
    retailer_count: Mapped[int] = mapped_column(Integer, default=0)
    retailer_names: Mapped[list] = mapped_column(JSON, default=list)
    avg_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    # Momentum vs previous week
    momentum_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    prev_trend_id: Mapped[Optional[int]] = mapped_column(ForeignKey("trends.id"), nullable=True)

    # Top attributes driving the cluster
    dominant_colours: Mapped[list] = mapped_column(JSON, default=list)
    dominant_materials: Mapped[list] = mapped_column(JSON, default=list)
    dominant_patterns: Mapped[list] = mapped_column(JSON, default=list)
    dominant_styles: Mapped[list] = mapped_column(JSON, default=list)

    # Geographic and pricing context (from Claude analysis)
    markets: Mapped[list] = mapped_column(JSON, default=list)           # ["US", "AU", "GB"]
    price_tier: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)  # budget|mid|premium|luxury

    generation: Mapped[int] = mapped_column(Integer, default=1)  # which Try Again run produced this trend
    # Market tier this trend belongs to — 'luxury' / 'middle' / 'mass'.
    # NULL on legacy trends generated before segmentation (2026-08-08);
    # segmented views auto-hide those. Enables per-tier momentum tracking
    # and the cross-tier Compare-tiers diffusion view.
    market_segment: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        Index("ix_trend_week_start", "week_start"),
        Index("ix_trend_category", "category"),
        Index("ix_trend_generation", "week_start", "generation"),
        Index("ix_trend_segment", "week_start", "market_segment", "generation"),
    )

    examples: Mapped[list["TrendExample"]] = relationship(back_populates="trend")


class TrendExample(Base):
    """Product examples that best represent a trend."""
    __tablename__ = "trend_examples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trend_id: Mapped[int] = mapped_column(ForeignKey("trends.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    relevance_score: Mapped[float] = mapped_column(Float, default=1.0)
    is_hero: Mapped[bool] = mapped_column(Boolean, default=False)

    __table_args__ = (
        UniqueConstraint("trend_id", "product_id"),
    )

    trend: Mapped["Trend"] = relationship(back_populates="examples")
    product: Mapped["Product"] = relationship(back_populates="trend_examples")


class AldiUploadStatus(str, enum.Enum):
    UPLOADING = "uploading"   # NEW: session is accepting more files
    PENDING = "pending"
    ANALYSING = "analysing"
    GENERATING = "generating"
    DONE = "done"
    FAILED = "failed"


class AldiSession(Base):
    """A group of uploaded Aldi trend documents analysed together."""
    __tablename__ = "aldi_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # User-chosen label shown in the sessions sidebar. NULL = unnamed; the
    # frontend falls back to "N documents".
    name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    status: Mapped[AldiUploadStatus] = mapped_column(
        SAEnum(AldiUploadStatus), default=AldiUploadStatus.PENDING
    )
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Merged trend intelligence (combined from all uploads in session)
    themes: Mapped[list] = mapped_column(JSON, default=list)
    colour_palette: Mapped[list] = mapped_column(JSON, default=list)
    colour_hex: Mapped[list] = mapped_column(JSON, default=list)
    key_materials: Mapped[list] = mapped_column(JSON, default=list)
    key_prints: Mapped[list] = mapped_column(JSON, default=list)
    product_categories: Mapped[list] = mapped_column(JSON, default=list)
    season_occasion: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    mood_descriptors: Mapped[list] = mapped_column(JSON, default=list)
    # Claude-decided keywords for pre-filtering product name matches on
    # strongly thematic mood boards (Halloween, Christmas, etc.). Empty
    # list = stylistic board, fall through to pure semantic search.
    filter_keywords: Mapped[list] = mapped_column(JSON, default=list)
    # How many products cleared the similar-products query on the last
    # generation. Used by the frontend to show a low-match warning when
    # the mood board falls outside the catalogue's coverage.
    similar_products_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Session trend digest (Phase 2, 2026-11-01): themes T1..Tn as the report
    # names them, each with element references into the uploads' inventories.
    # Built once when all uploads are analysed; reused by both teams and every
    # Try Again of the web recommender. {} = not built (yet).
    trend_digest: Mapped[dict] = mapped_column(JSON, default=dict)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    uploads: Mapped[list["AldiUpload"]] = relationship(
        back_populates="session", lazy="selectin"
    )
    ideas: Mapped[list["AldiProductIdea"]] = relationship(
        "AldiProductIdea",
        primaryjoin="AldiProductIdea.session_id == AldiSession.id",
        foreign_keys="[AldiProductIdea.session_id]",
        back_populates="session",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    __table_args__ = (
        Index("ix_aldi_sessions_status", "status"),
    )


class AldiUpload(Base):
    """An uploaded Aldi trend mood-board document."""
    __tablename__ = "aldi_uploads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[Optional[int]] = mapped_column(ForeignKey("aldi_sessions.id"), nullable=True)
    filename: Mapped[str] = mapped_column(String(500), nullable=False)
    file_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    file_type: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[AldiUploadStatus] = mapped_column(SAEnum(AldiUploadStatus), default=AldiUploadStatus.PENDING)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Extracted trend intelligence (per-document)
    themes: Mapped[list] = mapped_column(JSON, default=list)
    colour_palette: Mapped[list] = mapped_column(JSON, default=list)
    colour_hex: Mapped[list] = mapped_column(JSON, default=list)
    key_materials: Mapped[list] = mapped_column(JSON, default=list)
    key_prints: Mapped[list] = mapped_column(JSON, default=list)
    product_categories: Mapped[list] = mapped_column(JSON, default=list)
    season_occasion: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    mood_descriptors: Mapped[list] = mapped_column(JSON, default=list)
    # Claude-decided keywords for pre-filtering the product-name match on
    # strongly thematic mood boards. Populated during analyse_aldi_upload
    # and later merged onto the session for cross-upload matching.
    filter_keywords: Mapped[list] = mapped_column(JSON, default=list)
    raw_analysis: Mapped[dict] = mapped_column(JSON, default=dict)
    # Per-screenshot element inventory (Phase 2, 2026-11-01): every photo,
    # swatch strip, label and table row with a normalised bbox, so the web
    # recommender can cite "page 1, E4" and the UI can draw the box. See
    # analysis/aldi_inventory.py. Empty list = not inventoried (yet).
    elements: Mapped[list] = mapped_column(JSON, default=list)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    session: Mapped[Optional["AldiSession"]] = relationship(back_populates="uploads")
    ideas: Mapped[list["AldiProductIdea"]] = relationship(
        back_populates="upload",
        cascade="all, delete-orphan",
        lazy="selectin",
        foreign_keys="[AldiProductIdea.upload_id]",
    )

    __table_args__ = (
        Index("ix_aldi_uploads_status", "status"),
        Index("ix_aldi_uploads_session_id", "session_id"),
    )


class AldiProductIdea(Base):
    """A Claude-generated product idea from an Aldi trend document or session."""
    __tablename__ = "aldi_product_ideas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    upload_id: Mapped[Optional[int]] = mapped_column(ForeignKey("aldi_uploads.id"), nullable=True)
    session_id: Mapped[Optional[int]] = mapped_column(ForeignKey("aldi_sessions.id"), nullable=True)
    generation: Mapped[int] = mapped_column(Integer, default=1)
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(200), nullable=False)
    price_point: Mapped[str] = mapped_column(String(100), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    inspired_by_product_ids: Mapped[list] = mapped_column(JSON, default=list)
    inspired_by_products: Mapped[list] = mapped_column(JSON, default=list)
    # New shape (2026-08-06): keyword list Claude assigns to the cluster so
    # the frontend's "View all N products" modal can run a LIVE paginated
    # query against the full match pool rather than just Claude's ~40 samples.
    # Empty list for legacy synthesized ideas.
    filter_keywords: Mapped[list] = mapped_column(JSON, default=list)
    # 'cluster' for the new sub-theme-of-real-products shape.
    # NULL for legacy synthesized product ideas — frontend renders those
    # with the old IdeaCard UI so historical sessions still work.
    kind: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    upload: Mapped[Optional["AldiUpload"]] = relationship(
        back_populates="ideas",
        foreign_keys="[AldiProductIdea.upload_id]",
    )
    session: Mapped[Optional["AldiSession"]] = relationship(
        back_populates="ideas",
        foreign_keys="[AldiProductIdea.session_id]",
    )

    __table_args__ = (
        Index("ix_aldi_ideas_upload_id", "upload_id"),
        Index("ix_aldi_ideas_session_id", "session_id"),
    )


# ── ALDI web product recommender (Phase 3, 2026-11-01) ───────────────────────
# One run = one click of "Product Recommendations" / "Try Again" for one
# team on one session. Candidates are the per-session, per-team pool the
# pipeline discovers and verifies; recommendations are the picks a run
# showed; feedback is the buyer's Good / Bad with a note; preferences hold
# the team's standing memo and price band; preferred retailers is the
# tiered list from the prompt.

class AldiRecommendationRun(Base):
    __tablename__ = "aldi_recommendation_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("aldi_sessions.id", ondelete="CASCADE"), nullable=False)
    team: Mapped[str] = mapped_column(String(20), nullable=False)
    generation: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default="queued")   # queued | running | done | failed | cancelled
    stage: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    prompt_version: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    searches: Mapped[int] = mapped_column(Integer, default=0)
    fetches: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    search_queries: Mapped[list] = mapped_column(JSON, default=list)
    near_misses: Mapped[list] = mapped_column(JSON, default=list)
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    # Live progress while the run is in flight (2026-11-22): counters, the
    # latest searches, retailers searched, products just checked.
    progress: Mapped[Optional[dict]] = mapped_column(JSON, default=dict, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    recommendations: Mapped[list["AldiRecommendation"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", lazy="selectin",
        order_by="AldiRecommendation.position",
    )

    __table_args__ = (
        Index("ix_aldi_rec_runs_session_team", "session_id", "team"),
    )


class AldiCandidate(Base):
    """A product URL the pipeline found for a session + team. Verified
    facts live in `facts`; a candidate is reused by every later run of the
    same team on the same session (Try Again gets cheaper)."""
    __tablename__ = "aldi_candidates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("aldi_sessions.id", ondelete="CASCADE"), nullable=False)
    team: Mapped[str] = mapped_column(String(20), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    url_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    domain: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    title: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    snippet: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    source_query: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    theme_id: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    fit_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    first_run_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    verify_status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | verified | blocked | dead | not_product | error
    facts: Mapped[dict] = mapped_column(JSON, default=dict)
    og_image: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    discovered_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("session_id", "team", "url_hash", name="uq_aldi_candidates_session_team_url"),
        Index("ix_aldi_candidates_session_team", "session_id", "team"),
    )


class AldiRecommendation(Base):
    __tablename__ = "aldi_recommendations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("aldi_recommendation_runs.id", ondelete="CASCADE"), nullable=False)
    session_id: Mapped[int] = mapped_column(ForeignKey("aldi_sessions.id", ondelete="CASCADE"), nullable=False)
    team: Mapped[str] = mapped_column(String(20), nullable=False)
    # "pick" (one of the five) or "near_miss" (listed with the criterion it
    # failed). Near misses carry feedback too: a Good on one tells the next
    # run the buyer would accept it despite that criterion. (2026-11-04)
    kind: Mapped[str] = mapped_column(String(12), default="pick")
    fails: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    candidate_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    product_name: Mapped[str] = mapped_column(String(300), nullable=False)
    retailer: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    retailer_tier: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    price_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    material_family: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    theme_id: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    theme_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    evidence: Mapped[list] = mapped_column(JSON, default=list)      # [{upload_id, element_id, page, description}]
    how_it_matches: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    demand_evidence: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    verification_status: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    page_title: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    thumbnail: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    thumbnail_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Phase 5: weekly link re-check (ok | gone | blocked) — see recheck_aldi_links.
    link_status: Mapped[Optional[str]] = mapped_column(String(12), nullable=True)
    link_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    run: Mapped["AldiRecommendationRun"] = relationship(back_populates="recommendations")
    feedback: Mapped[list["AldiRecommendationFeedback"]] = relationship(
        back_populates="recommendation", cascade="all, delete-orphan", lazy="selectin",
        order_by="AldiRecommendationFeedback.created_at",
    )

    __table_args__ = (
        Index("ix_aldi_recs_session_team", "session_id", "team"),
        Index("ix_aldi_recs_run", "run_id"),
    )


class AldiRecommendationFeedback(Base):
    """One Good / Bad from a buyer. Durable (2026-11-04): it carries the
    product details the distiller needs, and deleting the report, run or
    recommendation it came from only nulls the references — the judgment
    itself is never lost."""
    __tablename__ = "aldi_recommendation_feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    recommendation_id: Mapped[Optional[int]] = mapped_column(ForeignKey("aldi_recommendations.id", ondelete="SET NULL"), nullable=True)
    verdict: Mapped[str] = mapped_column(String(8), nullable=False)   # good | bad
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    # Denormalised at insert so the row stands on its own.
    team: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    session_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    product_name: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    retailer: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    price_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    material_family: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    kind: Mapped[Optional[str]] = mapped_column(String(12), nullable=True)      # pick | near_miss
    fails: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    theme_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)

    recommendation: Mapped[Optional["AldiRecommendation"]] = relationship(back_populates="feedback")

    __table_args__ = (
        Index("ix_aldi_rec_feedback_rec", "recommendation_id"),
    )


class AldiTeamPreference(Base):
    __tablename__ = "aldi_team_preferences"

    team: Mapped[str] = mapped_column(String(20), primary_key=True)
    memo: Mapped[str] = mapped_column(Text, default="")
    price_min: Mapped[float] = mapped_column(Float, default=15.0)
    price_max: Mapped[float] = mapped_column(Float, default=60.0)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # Phase 5 (2026-11-04): standing rules distilled from all of the team's
    # feedback across reports (tasks.aldi_recommend_tasks.distill_team_feedback).
    # Editable by the buyer; read by every run alongside `memo`.
    learned_rules: Mapped[str] = mapped_column(Text, default="")
    distilled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    distilled_count: Mapped[int] = mapped_column(Integer, default=0)   # feedback rows at last distillation


class AldiPreferredRetailer(Base):
    __tablename__ = "aldi_preferred_retailers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    domain: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    tier: Mapped[str] = mapped_column(String(30), nullable=False)
    priority: Mapped[str] = mapped_column(String(10), default="normal")   # high | normal | low
    country: Mapped[str] = mapped_column(String(2), default="US")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class LlmCall(Base):
    """One Claude API call: tokens, server-tool counts and USD cost.

    Written by analysis/llm_usage.py for every tracked call (2026-11-01).
    `rates` holds the per-MTok prices the row was costed with; `ref_type`
    / `ref_id` point at the row the call served (catalogue_image, aldi_upload,
    aldi_session, …) so the Costs page can link back to it."""
    __tablename__ = "llm_calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    feature: Mapped[str] = mapped_column(String(60), nullable=False)
    model: Mapped[str] = mapped_column(String(80), nullable=False)
    ref_type: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    ref_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    web_searches: Mapped[int] = mapped_column(Integer, default=0)
    web_fetches: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="ok")
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    rates: Mapped[dict] = mapped_column(JSON, default=dict)

    __table_args__ = (
        Index("ix_llm_calls_created_at", "created_at"),
        Index("ix_llm_calls_feature", "feature"),
        Index("ix_llm_calls_ref", "ref_type", "ref_id"),
    )


class FragranceTrend(Base):
    """An identified candle/fragrance trend."""
    __tablename__ = "fragrance_trends"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    week_start: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    name: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[TrendStatus] = mapped_column(SAEnum(TrendStatus), default=TrendStatus.NEW)

    product_count: Mapped[int] = mapped_column(Integer, default=0)
    retailer_count: Mapped[int] = mapped_column(Integer, default=0)
    retailer_names: Mapped[list] = mapped_column(JSON, default=list)
    avg_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    momentum_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    prev_trend_id: Mapped[Optional[int]] = mapped_column(ForeignKey("fragrance_trends.id"), nullable=True)

    dominant_colours: Mapped[list] = mapped_column(JSON, default=list)
    dominant_materials: Mapped[list] = mapped_column(JSON, default=list)
    container_styles: Mapped[list] = mapped_column(JSON, default=list)
    scent_families: Mapped[list] = mapped_column(JSON, default=list)
    sustainability_signals: Mapped[list] = mapped_column(JSON, default=list)
    markets: Mapped[list] = mapped_column(JSON, default=list)
    price_tier: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    # New (2026-08-06): 5-15 lowercase words a matching product NAME
    # would contain. Powers the live "View all N products" modal — the
    # cluster's keyword list intersects the mood-board / theme words so
    # a "Vanilla Bourbon" trend actually returns vanilla-bourbon-adjacent
    # products, not every candle in the catalogue. Empty on legacy rows.
    filter_keywords: Mapped[list] = mapped_column(JSON, default=list)
    # Cached count of every fragrance product matching this trend's
    # filter_keywords + the fragrance keyword scope + image gate.
    # Populated once at trend creation; API reads this rather than
    # running the live word-boundary regex on every page load (that
    # was a ~3-5s per-trend query against the 156k-product catalogue,
    # multiplied by ~9 trends per set → 30s+ tab switches).
    matching_product_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    generation: Mapped[int] = mapped_column(Integer, default=1)
    # Market tier this fragrance trend belongs to — 'luxury' / 'middle' /
    # 'mass'. NULL on legacy trends (pre-2026-08-08); segmented views
    # auto-hide those.
    market_segment: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        Index("ix_fragrance_trend_week_start", "week_start"),
        Index("ix_fragrance_trend_category", "category"),
        Index("ix_fragrance_trend_generation", "week_start", "generation"),
        Index("ix_fragrance_trend_segment", "week_start", "market_segment", "generation"),
    )

    examples: Mapped[list["FragranceTrendExample"]] = relationship(back_populates="trend")


class FragranceTrendExample(Base):
    """Product examples that best represent a fragrance trend."""
    __tablename__ = "fragrance_trend_examples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trend_id: Mapped[int] = mapped_column(ForeignKey("fragrance_trends.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    relevance_score: Mapped[float] = mapped_column(Float, default=1.0)
    is_hero: Mapped[bool] = mapped_column(Boolean, default=False)

    __table_args__ = (
        UniqueConstraint("trend_id", "product_id"),
    )

    trend: Mapped["FragranceTrend"] = relationship(back_populates="examples")
    product: Mapped["Product"] = relationship(back_populates="fragrance_trend_examples")


class FragranceTrendReport(Base):
    """Fragrance trend report metadata."""
    __tablename__ = "fragrance_trend_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    week_start: Mapped[datetime] = mapped_column(DateTime, nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    trend_ids: Mapped[list] = mapped_column(JSON, default=list)
    total_products_analysed: Mapped[int] = mapped_column(Integer, default=0)
    retailers_covered: Mapped[int] = mapped_column(Integer, default=0)
    generation_count: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class TrendReport(Base):
    """Weekly trend report metadata."""
    __tablename__ = "trend_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    week_start: Mapped[datetime] = mapped_column(DateTime, nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    trend_ids: Mapped[list] = mapped_column(JSON, default=list)
    html_path: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    pdf_path: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    total_products_analysed: Mapped[int] = mapped_column(Integer, default=0)
    retailers_covered: Mapped[int] = mapped_column(Integer, default=0)
    generation_count: Mapped[int] = mapped_column(Integer, default=1)  # how many Try Again runs
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


# ── In-store Products feature ─────────────────────────────────────────────────

class InStoreStatus(str, enum.Enum):
    UPLOADING = "uploading"   # NEW
    PENDING = "pending"
    ANALYSING = "analysing"
    GENERATING = "generating"
    DONE = "done"
    FAILED = "failed"


class InStoreSession(Base):
    __tablename__ = "instore_sessions"
    id = mapped_column(Integer, primary_key=True)
    name = mapped_column(String, nullable=True)
    status = mapped_column(SAEnum(InStoreStatus, name="instorestatus"), default=InStoreStatus.PENDING, nullable=False)
    error_message = mapped_column(Text, nullable=True)
    trend_report = mapped_column(JSON, nullable=True)          # latest generation (backward compat)
    generation_count = mapped_column(Integer, default=1)       # how many generations have been run
    trend_report_all = mapped_column(JSON, default=list)       # all generations [{generation, lens, created_at, trends}]
    created_at = mapped_column(DateTime, default=datetime.utcnow)
    updated_at = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    products = relationship("InStoreProduct", back_populates="session", cascade="all, delete-orphan", lazy="select")


class InStoreProduct(Base):
    __tablename__ = "instore_products"
    id = mapped_column(Integer, primary_key=True)
    session_id = mapped_column(Integer, ForeignKey("instore_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    filename = mapped_column(String, nullable=False)
    file_path = mapped_column(String, nullable=False)
    file_type = mapped_column(String, nullable=False)
    status = mapped_column(SAEnum(InStoreStatus, name="instorestatus"), default=InStoreStatus.PENDING, nullable=False)
    error_message = mapped_column(Text, nullable=True)
    product_name = mapped_column(String, nullable=True)
    category = mapped_column(String, nullable=True)
    price = mapped_column(String, nullable=True)
    colours = mapped_column(JSON, nullable=True)
    materials = mapped_column(JSON, nullable=True)
    style_tags = mapped_column(JSON, nullable=True)
    patterns = mapped_column(JSON, nullable=True)
    mood = mapped_column(JSON, nullable=True)
    raw_analysis = mapped_column(JSON, nullable=True)
    created_at = mapped_column(DateTime, default=datetime.utcnow)
    updated_at = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    session = relationship("InStoreSession", back_populates="products")


# ── In-store Products Catalogue (standalone — no sessions) ────────────────────

class InStoreCatalogueImage(Base):
    """A single uploaded image. One image may contain many products (Mode B)."""
    __tablename__ = "instore_catalogue_images"
    id = mapped_column(Integer, primary_key=True)
    filename = mapped_column(String, nullable=False)
    file_path = mapped_column(String, nullable=False)
    file_type = mapped_column(String, nullable=False)
    sha256_hash = mapped_column(String(64), nullable=False, unique=True, index=True)
    status = mapped_column(String(20), default="pending", nullable=False, index=True)
    retailer = mapped_column(String(100), nullable=True, index=True)
    # Country where the photo was taken. Constrained to 'AU' or 'US' in the
    # UI; default 'US' keeps backfilled rows consistent with what was scraped
    # before the country field existed.
    country = mapped_column(String(2), nullable=False, default="US", server_default="US", index=True)
    error_message = mapped_column(Text, nullable=True)
    item_count = mapped_column(Integer, default=0)
    raw_analysis = mapped_column(JSON, nullable=True)
    created_at = mapped_column(DateTime, default=datetime.utcnow, index=True)
    updated_at = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    # Downsized JPEG staged for the worker, which can't read the upload
    # volume. Set at upload / retry; NULLed once analysis reaches a terminal
    # state so Postgres only ever holds in-flight payloads. The Celery
    # message carries just the image id. See analysis/catalogue_payload.py.
    # (2026-09-28)
    vision_payload = mapped_column(LargeBinary, nullable=True)
    vision_payload_type = mapped_column(String(10), nullable=True)
    items = relationship("InStoreCatalogueItem", back_populates="image", cascade="all, delete-orphan", lazy="select")


class InStoreCatalogueItem(Base):
    """A single product detected within a catalogue image."""
    __tablename__ = "instore_catalogue_items"
    id = mapped_column(Integer, primary_key=True)
    image_id = mapped_column(Integer, ForeignKey("instore_catalogue_images.id", ondelete="CASCADE"), nullable=False, index=True)
    product_name = mapped_column(String, nullable=False)
    # Taxonomy (mirrors the shared taxonomy used by Online Products).
    # category was previously a tiny set (Kitchen & Dining | Home & Decor |
    # Candles | Other); now uses the shared catalog (9 cats / 26 subs / 105
    # segments). Nullable because backfill may fail to classify some items.
    category = mapped_column(String(500), nullable=True, index=True)
    subcategory = mapped_column(String(500), nullable=True, index=True)
    product_segment = mapped_column(String(500), nullable=True, index=True)
    prominence = mapped_column(String(20), nullable=True, index=True)  # hero | main | peripheral | background
    # 1024-dim voyage-3 semantic embedding (same shape as
    # ProductAttributes.embedding) — drives clustering in InStoreTrendEngine.
    embedding = mapped_column(Vector(1024), nullable=True)
    bbox = mapped_column(JSON, nullable=True)                          # [x, y, w, h] normalized 0..1
    cropped_file_path = mapped_column(String, nullable=True)           # disk path to cropped JPEG
    colours = mapped_column(JSON, nullable=True)
    materials = mapped_column(JSON, nullable=True)
    patterns = mapped_column(JSON, nullable=True)
    style_tags = mapped_column(JSON, nullable=True)
    confidence = mapped_column(String(10), nullable=True)  # stored as str to allow null
    created_at = mapped_column(DateTime, default=datetime.utcnow)
    updated_at = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    image = relationship("InStoreCatalogueImage", back_populates="items")


# ── In-store Trends (catalogue-driven trend analysis) ─────────────────────────
# Parallel to TrendReport / Trend but reads from InStoreCatalogueItem instead
# of Product. Run via the InStoreTrendEngine.

class InStoreTrendReport(Base):
    """Trend report run over the In-store Products catalogue."""
    __tablename__ = "instore_trend_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    week_start: Mapped[datetime] = mapped_column(DateTime, nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    trend_ids: Mapped[list] = mapped_column(JSON, default=list)
    total_items_analysed: Mapped[int] = mapped_column(Integer, default=0)
    generation_count: Mapped[int] = mapped_column(Integer, default=1)
    # Time window used by the latest run of this report. NULL = all time.
    # A buyer running "Last 3 months" then re-running "Last 6 months"
    # updates this to 6 — the value reflects the most recent Try Again,
    # not per-Set. Displayed in the header so buyers know what horizon
    # produced these trends. (2026-09-10)
    months_window: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class InStoreTrend(Base):
    """An identified trend cluster from an in-store trend run."""
    __tablename__ = "instore_trends"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    week_start: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    name: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)

    category: Mapped[str] = mapped_column(String(100), nullable=False)   # colour / material / pattern / style / shape
    status: Mapped[TrendStatus] = mapped_column(SAEnum(TrendStatus), default=TrendStatus.NEW)

    # Metrics — no retailer count for in-store (retailer field is free-text/blank)
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    momentum_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    prev_trend_id: Mapped[Optional[int]] = mapped_column(ForeignKey("instore_trends.id"), nullable=True)

    # Dominant attributes
    dominant_colours: Mapped[list] = mapped_column(JSON, default=list)
    dominant_materials: Mapped[list] = mapped_column(JSON, default=list)
    dominant_patterns: Mapped[list] = mapped_column(JSON, default=list)
    dominant_styles: Mapped[list] = mapped_column(JSON, default=list)
    dominant_taxonomy: Mapped[list] = mapped_column(JSON, default=list)  # ["Kitchenware > Cookware", ...]

    generation: Mapped[int] = mapped_column(Integer, default=1)
    # Time-horizon the Set this trend belongs to was analysed with.
    # NULL = all time; 0 = current month; 1 = previous month only;
    # N>=2 = trailing N calendar months including current.
    # Per-trend (not per-report) so Set tabs can label their own
    # horizon and buyers can compare sets run against different windows.
    # (2026-09-10)
    months_window: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    # Country this Set was scoped to. NULL = mixed (analysed across
    # every country's shelf photos). "US" / "AU". Kept per-trend rather
    # than per-report so each Set carries its own country tag, matching
    # months_window's shape. (2026-09-10)
    country: Mapped[Optional[str]] = mapped_column(String(2), nullable=True, default=None)
    # Retailer this Set was scoped to — a single store walk. NULL = all
    # retailers in the country (market-level aggregate). Matches the
    # free-text InStoreCatalogueImage.retailer value. (2026-09-10)
    retailer: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, default=None)
    # The calendar month this Set analysed, "YYYY-MM" (2026-12-01). In-store
    # Trends now runs one month at a time; legacy "This month" / "Last
    # month" Sets are back-filled from their run date, and legacy
    # multi-month / all-time Sets stay NULL (hidden on the page).
    period_month: Mapped[Optional[str]] = mapped_column(String(7), nullable=True, default=None, index=True)
    # The sample products Claude named as proof of this trend (2026-12-29):
    # shown first as its example photos. Empty = Claude could not back the
    # trend with a product it saw ("weak evidence" on the card). NULL on
    # trends from before this was asked.
    evidence_item_ids: Mapped[Optional[list]] = mapped_column(JSON, nullable=True, default=None)
    # How its example photos were chosen (2026-12-30): {"hero": n, "main": n,
    # "checked": n, "tier": "hero"|"main"|None, "unchecked": bool} - shortlist
    # sizes per tier, photos the AI looked at, where the kept ones came from.
    # Explains an empty card ("no product matched" vs "AI rejected them").
    example_check: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True, default=None)
    # Buyer-voice momentum for this single store walk. One of:
    # emerging | noted | prominent | strong_focus | shifting. Mirrors the
    # vocabulary on the buying team's trend boards. `status` is derived
    # from this for anything still keyed on the old enum. (2026-09-10)
    momentum: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class InStoreTrendExample(Base):
    """Pivot — which catalogue items exemplify which trend."""
    __tablename__ = "instore_trend_examples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trend_id: Mapped[int] = mapped_column(ForeignKey("instore_trends.id"), nullable=False)
    item_id: Mapped[int] = mapped_column(ForeignKey("instore_catalogue_items.id"), nullable=False)
    relevance_score: Mapped[float] = mapped_column(Float, default=1.0)
    is_hero: Mapped[bool] = mapped_column(Boolean, default=False)

    __table_args__ = (
        UniqueConstraint("trend_id", "item_id"),
    )


class InStoreTrendRecommendation(Base):
    """Online Products matched to an in-store trend via embedding similarity.
    Lets the in-store trend card surface concrete buy-able products from the
    Online Products database that share the trend's visual/material DNA."""
    __tablename__ = "instore_trend_recommendations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trend_id: Mapped[int] = mapped_column(ForeignKey("instore_trends.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    similarity: Mapped[float] = mapped_column(Float, nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint("trend_id", "product_id"),
        Index("ix_instore_trend_rec_trend", "trend_id"),
    )


# ── Ranksharp Catalogue (products Ranksharp has sold to ALDI) ─────────────────
# Phase 1: browse + search + match to trends. Phase 3 (later): gap analysis
# against other retailers' catalogues.

class RanksharpProduct(Base):
    """A product Ranksharp has sold. Uniquely identified by SKU. One row
    per distinct product; sale events (each PO) live on RanksharpProductSale.

    CSV uploads are APPEND-ONLY on this table — an existing SKU is never
    overwritten by a re-upload. Corrections happen via a separate edit UI
    (Phase 2)."""
    __tablename__ = "ranksharp_products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sku: Mapped[str] = mapped_column(String(200), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # On-disk path to the uploaded product image (JPEG/PNG/WEBP or the
    # first-page render of a PDF upload). Nullable — a product can be
    # created via CSV before its image is uploaded.
    image_path: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    # File extension of the stored image (jpg/png/webp) so the serving
    # endpoint sets the right content-type without sniffing.
    image_format: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    category: Mapped[Optional[str]] = mapped_column(String(500), nullable=True, index=True)
    subcategory: Mapped[Optional[str]] = mapped_column(String(500), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    sales: Mapped[list["RanksharpProductSale"]] = relationship(
        back_populates="product", cascade="all, delete-orphan", lazy="select",
    )


class RanksharpProductSale(Base):
    """A single PO / sale event for a Ranksharp product. One product can
    have many sale rows (multiple launches, multiple customers)."""
    __tablename__ = "ranksharp_product_sales"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("ranksharp_products.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    # Free-text customer name. Defaults to 'ALDI' today; the column stays
    # generic so Costco / Trader Joe's / etc. slot in later without a
    # schema migration.
    customer: Mapped[str] = mapped_column(String(200), nullable=False, default="ALDI")
    # Price Ranksharp charged the customer (wholesale). Currency below.
    price_wholesale: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    # Price the customer sold the product to their consumer.
    price_retail: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    currency: Mapped[Optional[str]] = mapped_column(String(5), nullable=True)
    # Units the customer purchased FROM Ranksharp (PO quantity — proxy
    # for demand; Ranksharp usually doesn't see sell-through).
    units_purchased: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    on_sale_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    product: Mapped["RanksharpProduct"] = relationship(back_populates="sales")


# ── In-store White Space (2026-11-29) ────────────────────────────────────────
# Month → three category reports (Home Storage, Tabletop & Candle, Food
# Storage). Each report holds its ALDI range (uploads + an editable product
# table) and the coverage check of the month's in-store themes against it.
# Spec: "White Space Discovery – Build Spec for In-store Trends".

class WsMonth(Base):
    """Shared inputs for one range month. The in-store analysis used is a Set
    (trend report + generation); NULL = the default (US, all retailers,
    that month, latest Set)."""
    __tablename__ = "ws_months"

    month: Mapped[str] = mapped_column(String(7), primary_key=True)          # "2026-09"
    analysis_report_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    analysis_generation: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class WsReport(Base):
    """One category report for one month."""
    __tablename__ = "ws_reports"
    __table_args__ = (UniqueConstraint("month", "category", name="uq_ws_report_month_category"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    month: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(30), nullable=False)         # home_storage | tabletop_candle | food_storage
    range_status: Mapped[str] = mapped_column(String(16), default="empty")    # empty | extracting | ready | failed
    range_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    range_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    coverage_status: Mapped[str] = mapped_column(String(16), default="none")  # none | queued | running | ready | failed
    coverage_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    coverage: Mapped[list] = mapped_column(JSON, default=list)                # one row per in-store theme
    coverage_analysis: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)  # the Set it was checked against
    gaps_approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class WsRangeUpload(Base):
    """One page of an ALDI range upload, stored as a JPEG so it can be shown,
    sent to the model and cropped per product. A PDF becomes one row per page."""
    __tablename__ = "ws_range_uploads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("ws_reports.id", ondelete="CASCADE"), nullable=False, index=True)
    filename: Mapped[str] = mapped_column(String(300), nullable=False)
    display_name: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    page: Mapped[int] = mapped_column(Integer, default=1)
    image: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending")        # pending | done | failed
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class WsRangeItem(Base):
    """One ALDI product in a category's range, extracted then checked by the team."""
    __tablename__ = "ws_range_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("ws_reports.id", ondelete="CASCADE"), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    upload_id: Mapped[Optional[int]] = mapped_column(ForeignKey("ws_range_uploads.id", ondelete="SET NULL"), nullable=True)
    bbox: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)         # [x, y, w, h], 0–1, on the upload image
    name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    type: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    material: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    colour: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    pattern: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    theme: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class WsMarketTheme(Base):
    """A market theme for White Space (2026-12-08): retailer themes from the
    month's per-retailer in-store analyses that describe the same look,
    merged. `set_keys` names the exact analyses merged ("<report>-<gen>,..."),
    so a new retailer run means a fresh merge; `batch` groups one merge.
    Coverage rows refer to one as trend_id = -id."""
    __tablename__ = "ws_market_themes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    period_month: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    country: Mapped[Optional[str]] = mapped_column(String(2), nullable=True)
    set_keys: Mapped[str] = mapped_column(Text, nullable=False)
    batch: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    category: Mapped[str] = mapped_column(String(60), nullable=False, default="theme")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    members: Mapped[list] = mapped_column(JSON, default=list)        # [{trend_id, retailer, name, item_count}]
    retailer_count: Mapped[int] = mapped_column(Integer, default=0)
    retailer_total: Mapped[int] = mapped_column(Integer, default=0)  # retailers in the merge
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    dominant_colours: Mapped[list] = mapped_column(JSON, default=list)
    dominant_materials: Mapped[list] = mapped_column(JSON, default=list)
    dominant_patterns: Mapped[list] = mapped_column(JSON, default=list)
    dominant_styles: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class WsTrendBible(Base):
    """Optional Trend Bible upload for a month (2026-11-30). Its directions
    are read once into `notes` and steer the white-space search."""
    __tablename__ = "ws_trend_bibles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    month: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    filename: Mapped[str] = mapped_column(String(300), nullable=False)
    display_name: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending")      # pending | done | failed
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class WsRun(Base):
    """One round of the white-space search for a category report and team:
    every approved theme searched, up to 5 products each (2026-11-30)."""
    __tablename__ = "ws_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("ws_reports.id", ondelete="CASCADE"), nullable=False, index=True)
    team: Mapped[str] = mapped_column(String(20), nullable=False)
    round: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default="queued")      # queued | running | done | failed | cancelled
    progress: Mapped[Optional[dict]] = mapped_column(JSON, default=dict, nullable=True)
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    searches: Mapped[int] = mapped_column(Integer, default=0)
    fetches: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class WsRec(Base):
    """A product found for one theme in a round: a pick or a near miss."""
    __tablename__ = "ws_recs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("ws_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    report_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    team: Mapped[str] = mapped_column(String(20), nullable=False)
    trend_id: Mapped[int] = mapped_column(Integer, nullable=False)
    theme_name: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    kind: Mapped[str] = mapped_column(String(12), default="pick")           # pick | near_miss
    position: Mapped[int] = mapped_column(Integer, default=0)
    product_name: Mapped[str] = mapped_column(String(300), nullable=False)
    retailer: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    retailer_tier: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    price_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    thumbnail: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    thumbnail_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    variation_of: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    changed: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)    # pattern | colour | material | finish | form | new product type
    change_note: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    new_type: Mapped[bool] = mapped_column(Boolean, default=False)
    how_it_matches: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    demand_evidence: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    fails: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class WsFeedback(Base):
    """One Good / Bad judgment per product; survives deleting the round."""
    __tablename__ = "ws_feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rec_id: Mapped[Optional[int]] = mapped_column(ForeignKey("ws_recs.id", ondelete="SET NULL"), nullable=True, index=True)
    report_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    team: Mapped[str] = mapped_column(String(20), nullable=False)
    trend_id: Mapped[int] = mapped_column(Integer, nullable=False)
    verdict: Mapped[str] = mapped_column(String(8), nullable=False)         # good | bad
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    product_name: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    retailer: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    kind: Mapped[Optional[str]] = mapped_column(String(12), nullable=True)
    fails: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
