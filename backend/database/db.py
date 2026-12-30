"""Database engine and session management."""
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy import create_engine, text
from config import settings
from database.models import Base

# Async engine for FastAPI
async_engine = create_async_engine(
    settings.database_url,
    echo=False,
    pool_size=10,
    max_overflow=20,
)

AsyncSessionLocal = async_sessionmaker(
    bind=async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

# Sync engine for Celery tasks / Alembic
sync_engine = create_engine(settings.database_url_sync, echo=False)


async def get_db() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        yield session


async def init_db():
    """Create all tables and enable pgvector extension."""
    async with async_engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
        # Guard-checked migrations: each ADD COLUMN / ALTER COLUMN checks
        # information_schema first so we never attempt to acquire a lock on a
        # table that is already up-to-date. CREATE INDEX/TABLE use IF NOT EXISTS
        # which is safe on its own (no heavy lock on no-op).
        # Format: (sql, guard_sql) — only run sql if guard returns a row.
        # Plain strings are always run (CREATE INDEX/TABLE with IF NOT EXISTS).
        def _col(table, col):
            """Guard: returns a row if the column already exists (skip ADD COLUMN)."""
            return (
                f"SELECT 1 FROM information_schema.columns "
                f"WHERE table_name='{table}' AND column_name='{col}'"
            )

        def _idx(index_name):
            """Guard: returns a row if the index already exists (skip CREATE INDEX)."""
            return f"SELECT 1 FROM pg_indexes WHERE indexname='{index_name}'"

        migrations = [
            ("ALTER TABLE trends ADD COLUMN IF NOT EXISTS markets JSONB DEFAULT '[]'",
             _col("trends", "markets")),
            ("ALTER TABLE trends ADD COLUMN IF NOT EXISTS price_tier VARCHAR(20)",
             _col("trends", "price_tier")),
            ("ALTER TABLE products ADD COLUMN IF NOT EXISTS is_best_seller BOOLEAN DEFAULT FALSE",
             _col("products", "is_best_seller")),
            ("CREATE INDEX IF NOT EXISTS ix_product_is_best_seller ON products (is_best_seller)",
             _idx("ix_product_is_best_seller")),
            ("ALTER TABLE products ADD COLUMN IF NOT EXISTS has_patent BOOLEAN DEFAULT FALSE",
             _col("products", "has_patent")),
            ("ALTER TABLE products ADD COLUMN IF NOT EXISTS is_new BOOLEAN DEFAULT TRUE",
             _col("products", "is_new")),
            ("ALTER TABLE products ADD COLUMN IF NOT EXISTS subcategory VARCHAR(500)",
             _col("products", "subcategory")),
            ("ALTER TABLE products ADD COLUMN IF NOT EXISTS product_segment VARCHAR(500)",
             _col("products", "product_segment")),
            ("ALTER TABLE aldi_uploads ADD COLUMN IF NOT EXISTS mood_descriptors JSONB DEFAULT '[]'",
             _col("aldi_uploads", "mood_descriptors")),
            ("ALTER TABLE aldi_uploads ADD COLUMN IF NOT EXISTS raw_analysis JSONB DEFAULT '{}'",
             _col("aldi_uploads", "raw_analysis")),
            "CREATE TABLE IF NOT EXISTS aldi_sessions (id SERIAL PRIMARY KEY, status VARCHAR(20) NOT NULL DEFAULT 'pending', error_message TEXT, themes JSONB DEFAULT '[]', colour_palette JSONB DEFAULT '[]', colour_hex JSONB DEFAULT '[]', key_materials JSONB DEFAULT '[]', key_prints JSONB DEFAULT '[]', product_categories JSONB DEFAULT '[]', season_occasion VARCHAR(200), mood_descriptors JSONB DEFAULT '[]', created_at TIMESTAMP DEFAULT NOW(), updated_at TIMESTAMP)",
            ("CREATE INDEX IF NOT EXISTS ix_aldi_sessions_status ON aldi_sessions (status)",
             _idx("ix_aldi_sessions_status")),
            ("ALTER TABLE aldi_uploads ADD COLUMN IF NOT EXISTS session_id INTEGER REFERENCES aldi_sessions(id) ON DELETE CASCADE",
             _col("aldi_uploads", "session_id")),
            ("CREATE INDEX IF NOT EXISTS ix_aldi_uploads_session_id ON aldi_uploads (session_id)",
             _idx("ix_aldi_uploads_session_id")),
            ("ALTER TABLE aldi_product_ideas ADD COLUMN IF NOT EXISTS session_id INTEGER REFERENCES aldi_sessions(id) ON DELETE CASCADE",
             _col("aldi_product_ideas", "session_id")),
            ("CREATE INDEX IF NOT EXISTS ix_aldi_ideas_session_id ON aldi_product_ideas (session_id)",
             _idx("ix_aldi_ideas_session_id")),
            ("ALTER TABLE aldi_product_ideas ADD COLUMN IF NOT EXISTS generation INTEGER DEFAULT 1",
             _col("aldi_product_ideas", "generation")),
            ("ALTER TABLE aldi_product_ideas ADD COLUMN IF NOT EXISTS inspired_by_product_ids JSONB DEFAULT '[]'",
             _col("aldi_product_ideas", "inspired_by_product_ids")),
            ("ALTER TABLE aldi_product_ideas ADD COLUMN IF NOT EXISTS inspired_by_products JSONB DEFAULT '[]'",
             _col("aldi_product_ideas", "inspired_by_products")),
            # Guard: skip if upload_id is ALREADY nullable (migration already applied)
            (
                "ALTER TABLE aldi_product_ideas ALTER COLUMN upload_id DROP NOT NULL",
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name='aldi_product_ideas' AND column_name='upload_id' AND is_nullable='YES'",
            ),
            "CREATE TABLE IF NOT EXISTS fragrance_trends (id SERIAL PRIMARY KEY, week_start TIMESTAMP NOT NULL, name VARCHAR(500) NOT NULL, description TEXT NOT NULL, rationale TEXT NOT NULL, category VARCHAR(100) NOT NULL, status VARCHAR(20) DEFAULT 'new', product_count INTEGER DEFAULT 0, retailer_count INTEGER DEFAULT 0, retailer_names JSONB DEFAULT '[]', avg_price FLOAT, momentum_pct FLOAT, prev_trend_id INTEGER REFERENCES fragrance_trends(id), dominant_colours JSONB DEFAULT '[]', dominant_materials JSONB DEFAULT '[]', container_styles JSONB DEFAULT '[]', scent_families JSONB DEFAULT '[]', sustainability_signals JSONB DEFAULT '[]', markets JSONB DEFAULT '[]', price_tier VARCHAR(20), created_at TIMESTAMP DEFAULT NOW())",
            ("CREATE INDEX IF NOT EXISTS ix_fragrance_trend_week_start ON fragrance_trends (week_start)",
             _idx("ix_fragrance_trend_week_start")),
            "CREATE TABLE IF NOT EXISTS fragrance_trend_examples (id SERIAL PRIMARY KEY, trend_id INTEGER NOT NULL REFERENCES fragrance_trends(id), product_id INTEGER NOT NULL REFERENCES products(id), relevance_score FLOAT DEFAULT 1.0, is_hero BOOLEAN DEFAULT FALSE, UNIQUE(trend_id, product_id))",
            "CREATE TABLE IF NOT EXISTS fragrance_trend_reports (id SERIAL PRIMARY KEY, week_start TIMESTAMP NOT NULL UNIQUE, title VARCHAR(500) NOT NULL, summary TEXT NOT NULL, trend_ids JSONB DEFAULT '[]', total_products_analysed INTEGER DEFAULT 0, retailers_covered INTEGER DEFAULT 0, created_at TIMESTAMP DEFAULT NOW())",
            ("ALTER TABLE trends ADD COLUMN IF NOT EXISTS generation INTEGER DEFAULT 1",
             _col("trends", "generation")),
            ("CREATE INDEX IF NOT EXISTS ix_trend_generation ON trends (week_start, generation)",
             _idx("ix_trend_generation")),
            ("ALTER TABLE trend_reports ADD COLUMN IF NOT EXISTS generation_count INTEGER DEFAULT 1",
             _col("trend_reports", "generation_count")),
            ("ALTER TABLE fragrance_trends ADD COLUMN IF NOT EXISTS generation INTEGER DEFAULT 1",
             _col("fragrance_trends", "generation")),
            ("CREATE INDEX IF NOT EXISTS ix_fragrance_trend_generation ON fragrance_trends (week_start, generation)",
             _idx("ix_fragrance_trend_generation")),
            ("ALTER TABLE fragrance_trend_reports ADD COLUMN IF NOT EXISTS generation_count INTEGER DEFAULT 1",
             _col("fragrance_trend_reports", "generation_count")),
            # In-store catalogue: prominence column for framing-aware filtering
            ("ALTER TABLE instore_catalogue_items ADD COLUMN IF NOT EXISTS prominence VARCHAR(20)",
             _col("instore_catalogue_items", "prominence")),
            ("CREATE INDEX IF NOT EXISTS ix_catalogue_items_prominence ON instore_catalogue_items (prominence)",
             _idx("ix_catalogue_items_prominence")),
            # In-store catalogue: retailer column on images (free-text with frontend autocomplete)
            ("ALTER TABLE instore_catalogue_images ADD COLUMN IF NOT EXISTS retailer VARCHAR(100)",
             _col("instore_catalogue_images", "retailer")),
            ("CREATE INDEX IF NOT EXISTS ix_catalogue_images_retailer ON instore_catalogue_images (retailer)",
             _idx("ix_catalogue_images_retailer")),
            # In-store catalogue: bbox + cropped file path for per-product cropped thumbnails
            ("ALTER TABLE instore_catalogue_items ADD COLUMN IF NOT EXISTS bbox JSONB",
             _col("instore_catalogue_items", "bbox")),
            ("ALTER TABLE instore_catalogue_items ADD COLUMN IF NOT EXISTS cropped_file_path VARCHAR(500)",
             _col("instore_catalogue_items", "cropped_file_path")),
            # In-store catalogue: switch to the shared 3-level taxonomy
            # (mirrors Online Products). Widen category; add subcategory +
            # product_segment; relax category NOT NULL so backfill can leave
            # unclassified items NULL rather than crashing.
            (
                "ALTER TABLE instore_catalogue_items ALTER COLUMN category TYPE VARCHAR(500)",
                "SELECT 1 FROM information_schema.columns WHERE table_name='instore_catalogue_items' "
                "AND column_name='category' AND character_maximum_length=500",
            ),
            (
                "ALTER TABLE instore_catalogue_items ALTER COLUMN category DROP NOT NULL",
                "SELECT 1 FROM information_schema.columns WHERE table_name='instore_catalogue_items' "
                "AND column_name='category' AND is_nullable='YES'",
            ),
            ("ALTER TABLE instore_catalogue_items ADD COLUMN IF NOT EXISTS subcategory VARCHAR(500)",
             _col("instore_catalogue_items", "subcategory")),
            ("ALTER TABLE instore_catalogue_items ADD COLUMN IF NOT EXISTS product_segment VARCHAR(500)",
             _col("instore_catalogue_items", "product_segment")),
            ("CREATE INDEX IF NOT EXISTS ix_catalogue_items_subcategory ON instore_catalogue_items (subcategory)",
             _idx("ix_catalogue_items_subcategory")),
            ("CREATE INDEX IF NOT EXISTS ix_catalogue_items_product_segment ON instore_catalogue_items (product_segment)",
             _idx("ix_catalogue_items_product_segment")),
            # In-store trend analysis: embeddings on catalogue items + the
            # report/trend/example tables that mirror Online Products' shape.
            ("ALTER TABLE instore_catalogue_items ADD COLUMN IF NOT EXISTS embedding vector(1536)",
             _col("instore_catalogue_items", "embedding")),
            # Online-product recommendations per in-store trend (top-N similar
            # products from the Products table by cosine similarity).
            ("CREATE TABLE IF NOT EXISTS instore_trend_recommendations ("
             "id SERIAL PRIMARY KEY, "
             "trend_id INTEGER NOT NULL REFERENCES instore_trends(id) ON DELETE CASCADE, "
             "product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE, "
             "similarity FLOAT NOT NULL, "
             "rank INTEGER NOT NULL, "
             "UNIQUE(trend_id, product_id))",
             "SELECT 1 FROM information_schema.tables WHERE table_name='instore_trend_recommendations'"),
            ("CREATE INDEX IF NOT EXISTS ix_instore_trend_rec_trend "
             "ON instore_trend_recommendations (trend_id)",
             _idx("ix_instore_trend_rec_trend")),
            # Upgrade from 1536-dim placeholder embeddings to 1024-dim
            # voyage-3 semantic embeddings. Drop + re-add the columns
            # (existing values were random and useless). Guard uses
            # format_type so it correctly detects whether the column is
            # already at vector(1024) — earlier attempts used `atttypmod - 4`
            # which is wrong for pgvector (atttypmod IS the dim, not dim+4),
            # causing the DROP to fire on every deploy and wipe embeddings.
            ("ALTER TABLE product_attributes DROP COLUMN IF EXISTS embedding",
             "SELECT 1 FROM pg_attribute a "
             "JOIN pg_class c ON a.attrelid = c.oid "
             "WHERE c.relname='product_attributes' AND a.attname='embedding' "
             "AND format_type(a.atttypid, a.atttypmod) = 'vector(1024)'"),
            ("ALTER TABLE product_attributes ADD COLUMN embedding vector(1024)",
             _col("product_attributes", "embedding")),
            ("ALTER TABLE instore_catalogue_items DROP COLUMN IF EXISTS embedding",
             "SELECT 1 FROM pg_attribute a "
             "JOIN pg_class c ON a.attrelid = c.oid "
             "WHERE c.relname='instore_catalogue_items' AND a.attname='embedding' "
             "AND format_type(a.atttypid, a.atttypmod) = 'vector(1024)'"),
            ("ALTER TABLE instore_catalogue_items ADD COLUMN embedding vector(1024)",
             _col("instore_catalogue_items", "embedding")),
            # product_attributes.fragrance was originally VARCHAR(200), but
            # multi-scent products (especially Aldi-style "Pink Jasmine (...);
            # Fern Grove (...); Rattan and Linen (...)" descriptions) blow
            # past 200 chars and raise StringDataRightTruncation, rolling
            # back the entire analyse_product transaction. Model declares
            # String(500); widen the live column to match. Guard fires when
            # already at 500, so this is idempotent.
            ("ALTER TABLE product_attributes ALTER COLUMN fragrance TYPE VARCHAR(500)",
             "SELECT 1 FROM information_schema.columns "
             "WHERE table_name='product_attributes' AND column_name='fragrance' "
             "AND character_maximum_length >= 500"),
            # Aldi hybrid keyword filter (2026-07-28). Vision extraction
            # now outputs filter_keywords for thematic mood boards
            # (Halloween etc.); those are stored per-upload and merged onto
            # the session for the pre-filter path.
            ("ALTER TABLE aldi_uploads ADD COLUMN IF NOT EXISTS filter_keywords JSONB DEFAULT '[]'",
             _col("aldi_uploads", "filter_keywords")),
            ("ALTER TABLE aldi_sessions ADD COLUMN IF NOT EXISTS filter_keywords JSONB DEFAULT '[]'",
             _col("aldi_sessions", "filter_keywords")),
            ("ALTER TABLE aldi_sessions ADD COLUMN IF NOT EXISTS similar_products_count INTEGER",
             _col("aldi_sessions", "similar_products_count")),
            # Aldi product clusters (2026-08-06). AldiProductIdea rows
            # generated by the NEW clustering flow store per-cluster
            # keywords used for the live "View all N products" query,
            # and `kind='cluster'` so the frontend renders them with the
            # new sub-theme card UI. Legacy rows keep kind NULL and the
            # old IdeaCard UI so historical sessions still work.
            ("ALTER TABLE aldi_product_ideas ADD COLUMN IF NOT EXISTS filter_keywords JSONB DEFAULT '[]'",
             _col("aldi_product_ideas", "filter_keywords")),
            ("ALTER TABLE aldi_product_ideas ADD COLUMN IF NOT EXISTS kind VARCHAR(20)",
             _col("aldi_product_ideas", "kind")),
            # Fragrance Trends parity with Product Trends (2026-08-06).
            # filter_keywords powers the live "View all N products" modal.
            # Legacy rows default to [] → frontend falls back to stored
            # FragranceTrendExample rows.
            ("ALTER TABLE fragrance_trends ADD COLUMN IF NOT EXISTS filter_keywords JSONB DEFAULT '[]'",
             _col("fragrance_trends", "filter_keywords")),
            ("ALTER TABLE fragrance_trends ADD COLUMN IF NOT EXISTS matching_product_count INTEGER",
             _col("fragrance_trends", "matching_product_count")),
            # Market segmentation (2026-08-08). Retailers get classified
            # into luxury / middle / mass; trends persist their segment
            # so we can run analysis per-tier and show the diffusion view.
            ("ALTER TABLE retailers ADD COLUMN IF NOT EXISTS market_segment VARCHAR(20)",
             _col("retailers", "market_segment")),
            ("CREATE INDEX IF NOT EXISTS ix_retailers_market_segment ON retailers (market_segment)",
             _idx("ix_retailers_market_segment")),
            ("ALTER TABLE trends ADD COLUMN IF NOT EXISTS market_segment VARCHAR(20)",
             _col("trends", "market_segment")),
            ("CREATE INDEX IF NOT EXISTS ix_trend_segment ON trends (week_start, market_segment, generation)",
             _idx("ix_trend_segment")),
            ("ALTER TABLE fragrance_trends ADD COLUMN IF NOT EXISTS market_segment VARCHAR(20)",
             _col("fragrance_trends", "market_segment")),
            ("CREATE INDEX IF NOT EXISTS ix_fragrance_trend_segment ON fragrance_trends (week_start, market_segment, generation)",
             _idx("ix_fragrance_trend_segment")),
            # Ranksharp Catalogue (2026-08-08) — products Ranksharp has
            # sold to ALDI (and, later, other customers). Sold as one
            # product row + many sale rows so a SKU can carry multiple
            # PO events across years and customers without duplication.
            "CREATE TABLE IF NOT EXISTS ranksharp_products ("
            "id SERIAL PRIMARY KEY, "
            "sku VARCHAR(200) NOT NULL UNIQUE, "
            "name VARCHAR(500) NOT NULL, "
            "description TEXT, "
            "image_path VARCHAR(1000), "
            "image_format VARCHAR(10), "
            "category VARCHAR(500), "
            "subcategory VARCHAR(500), "
            "created_at TIMESTAMP DEFAULT NOW(), "
            "updated_at TIMESTAMP DEFAULT NOW())",
            ("CREATE INDEX IF NOT EXISTS ix_ranksharp_products_sku ON ranksharp_products (sku)",
             _idx("ix_ranksharp_products_sku")),
            ("CREATE INDEX IF NOT EXISTS ix_ranksharp_products_category ON ranksharp_products (category)",
             _idx("ix_ranksharp_products_category")),
            ("CREATE INDEX IF NOT EXISTS ix_ranksharp_products_subcategory ON ranksharp_products (subcategory)",
             _idx("ix_ranksharp_products_subcategory")),
            "CREATE TABLE IF NOT EXISTS ranksharp_product_sales ("
            "id SERIAL PRIMARY KEY, "
            "product_id INTEGER NOT NULL REFERENCES ranksharp_products(id) ON DELETE CASCADE, "
            "customer VARCHAR(200) NOT NULL DEFAULT 'ALDI', "
            "price_wholesale FLOAT, "
            "price_retail FLOAT, "
            "currency VARCHAR(5), "
            "units_purchased INTEGER, "
            "on_sale_date TIMESTAMP, "
            "notes TEXT, "
            "created_at TIMESTAMP DEFAULT NOW())",
            ("CREATE INDEX IF NOT EXISTS ix_ranksharp_sales_product ON ranksharp_product_sales (product_id)",
             _idx("ix_ranksharp_sales_product")),
            ("CREATE INDEX IF NOT EXISTS ix_ranksharp_sales_date ON ranksharp_product_sales (on_sale_date)",
             _idx("ix_ranksharp_sales_date")),
            # ScrapeTier gains CSV for retailers fed by CSV upload rather
            # than a scraper. NOTE the label is the enum member NAME ('CSV'),
            # not its value ('csv'): SAEnum(PythonEnum) persists member names
            # by default, so the existing labels are API / HTTP / BROWSER.
            # A first attempt added a lowercase 'csv' label — harmless but
            # unused (Postgres can't drop enum labels); this adds the one
            # SQLAlchemy actually writes. Guard checks pg_enum so it's a
            # no-op once applied. (2026-09-14)
            ("ALTER TYPE scrapetier ADD VALUE IF NOT EXISTS 'CSV'",
             "SELECT 1 FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
             "WHERE t.typname = 'scrapetier' AND e.enumlabel = 'CSV'"),
            # In-store catalogue images: country tag (AU/US). Default 'US'
            # so existing rows backfill automatically.
            ("ALTER TABLE instore_catalogue_images ADD COLUMN IF NOT EXISTS "
             "country VARCHAR(2) NOT NULL DEFAULT 'US'",
             _col("instore_catalogue_images", "country")),
            # Staged vision payload (downsized JPEG) so the worker needn't
            # read the upload volume and Redis stops carrying image bytes.
            # Nulled when analysis reaches a terminal state. (2026-09-28)
            ("ALTER TABLE instore_catalogue_images ADD COLUMN IF NOT EXISTS "
             "vision_payload BYTEA",
             _col("instore_catalogue_images", "vision_payload")),
            ("ALTER TABLE instore_catalogue_images ADD COLUMN IF NOT EXISTS "
             "vision_payload_type VARCHAR(10)",
             _col("instore_catalogue_images", "vision_payload_type")),
            # In-store trend reports: months_window records the time
            # horizon the run analysed. NULL = all time. (2026-09-10)
            ("ALTER TABLE instore_trend_reports ADD COLUMN IF NOT EXISTS "
             "months_window INTEGER",
             _col("instore_trend_reports", "months_window")),
            # Per-trend horizon so each Set can label + delete
            # independently. NULL = all time. (2026-09-10)
            ("ALTER TABLE instore_trends ADD COLUMN IF NOT EXISTS "
             "months_window INTEGER",
             _col("instore_trends", "months_window")),
            # Per-trend country scope so buyers don't mix AU + US
            # shelves in a single analysis. NULL = mixed (legacy runs
            # + explicit 'All countries' runs). (2026-09-10)
            ("ALTER TABLE instore_trends ADD COLUMN IF NOT EXISTS "
             "country VARCHAR(2)",
             _col("instore_trends", "country")),
            # Per-trend retailer scope for single-store-walk Sets. NULL =
            # all retailers in the country. (2026-09-10)
            ("ALTER TABLE instore_trends ADD COLUMN IF NOT EXISTS "
             "retailer VARCHAR(100)",
             _col("instore_trends", "retailer")),
            # Buyer-voice momentum per trend (emerging / noted / prominent /
            # strong_focus / shifting). NULL on legacy rows. (2026-09-10)
            ("ALTER TABLE instore_trends ADD COLUMN IF NOT EXISTS "
             "momentum VARCHAR(20)",
             _col("instore_trends", "momentum")),
            # Backfill: every legacy Set was run against 100% US images
            # (all uploads to date are US), so tagging pre-existing
            # rows as US matches the reality of what was analysed.
            # Guarded so the update only runs once.
            ("UPDATE instore_trends SET country = 'US' WHERE country IS NULL",
             "SELECT 1 WHERE NOT EXISTS ("
             "SELECT 1 FROM instore_trends WHERE country IS NULL)"),
            # In-store Trends runs per calendar month (2026-12-01): each Set
            # records the month it analysed. Back-fill the single-month
            # legacy Sets from their run date (created_at is UTC, as the
            # engine's _month_range): "This month" (0) = the run's month,
            # "Last month" (1) = the month before. Multi-month / all-time
            # Sets stay NULL. Guarded: only runs while unfilled rows exist.
            ("ALTER TABLE instore_trends ADD COLUMN IF NOT EXISTS "
             "period_month VARCHAR(7)",
             _col("instore_trends", "period_month")),
            ("UPDATE instore_trends SET period_month = to_char("
             "date_trunc('month', created_at) - make_interval(months => months_window), 'YYYY-MM') "
             "WHERE period_month IS NULL AND months_window IN (0, 1) AND created_at IS NOT NULL",
             "SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM instore_trends WHERE period_month IS NULL "
             "AND months_window IN (0, 1) AND created_at IS NOT NULL)"),
            # Products Claude named as proof of each in-store trend (2026-12-29).
            ("ALTER TABLE instore_trends ADD COLUMN IF NOT EXISTS evidence_item_ids JSON",
             _col("instore_trends", "evidence_item_ids")),
            ("ALTER TABLE instore_trends ADD COLUMN IF NOT EXISTS example_check JSON",
             _col("instore_trends", "example_check")),
            ("CREATE INDEX IF NOT EXISTS ix_instore_trends_period_month "
             "ON instore_trends (period_month)",
             _idx("ix_instore_trends_period_month")),
            ("CREATE INDEX IF NOT EXISTS ix_instore_catalogue_images_country "
             "ON instore_catalogue_images (country)",
             _idx("ix_instore_catalogue_images_country")),
            # NOTE: attempted an HNSW index on product_attributes.embedding
            # to speed up voyage-3 cosine queries, but the build on 156k *
            # 1024-dim vectors overran Railway Postgres shared memory and
            # started returning DiskFullError on unrelated queries. Sequential
            # scan on 156k vectors is ~500ms-1s per hybrid search, which is
            # acceptable for on-demand search. If the index is present from a
            # prior deploy, drop it defensively so shared memory isn't held.
            ("DROP INDEX IF EXISTS ix_product_attributes_embedding_hnsw",
             "SELECT 1 WHERE NOT EXISTS ("
             "SELECT 1 FROM pg_class WHERE relname='ix_product_attributes_embedding_hnsw')"),
            # LLM cost ledger (2026-11-01) — see analysis/llm_usage.py.
            "CREATE TABLE IF NOT EXISTS llm_calls ("
            "id SERIAL PRIMARY KEY, created_at TIMESTAMP DEFAULT NOW(), "
            "feature VARCHAR(60) NOT NULL, model VARCHAR(80) NOT NULL, "
            "ref_type VARCHAR(40), ref_id INTEGER, "
            "input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0, "
            "cache_read_tokens INTEGER DEFAULT 0, cache_write_tokens INTEGER DEFAULT 0, "
            "web_searches INTEGER DEFAULT 0, web_fetches INTEGER DEFAULT 0, "
            "duration_ms INTEGER, status VARCHAR(10) DEFAULT 'ok', error TEXT, "
            "cost_usd FLOAT DEFAULT 0, rates JSONB DEFAULT '{}')",
            ("CREATE INDEX IF NOT EXISTS ix_llm_calls_created_at ON llm_calls (created_at)",
             _idx("ix_llm_calls_created_at")),
            ("CREATE INDEX IF NOT EXISTS ix_llm_calls_feature ON llm_calls (feature)",
             _idx("ix_llm_calls_feature")),
            ("CREATE INDEX IF NOT EXISTS ix_llm_calls_ref ON llm_calls (ref_type, ref_id)",
             _idx("ix_llm_calls_ref")),
            # ALDI screenshot inventory + session trend digest (Phase 2, 2026-11-01).
            ("ALTER TABLE aldi_uploads ADD COLUMN IF NOT EXISTS elements JSONB DEFAULT '[]'",
             _col("aldi_uploads", "elements")),
            ("ALTER TABLE aldi_sessions ADD COLUMN IF NOT EXISTS trend_digest JSONB DEFAULT '{}'",
             _col("aldi_sessions", "trend_digest")),
            # ALDI session names (2026-11-18): user-chosen sidebar label.
            ("ALTER TABLE aldi_sessions ADD COLUMN IF NOT EXISTS name VARCHAR(200)",
             _col("aldi_sessions", "name")),
            # Live run progress for the recommendations panel (2026-11-22).
            ("ALTER TABLE aldi_recommendation_runs ADD COLUMN IF NOT EXISTS progress JSONB DEFAULT '{}'",
             _col("aldi_recommendation_runs", "progress")),
            # ALDI web product recommender (Phase 3, 2026-11-01). Tables are
            # also created by create_all above; kept here for the record and
            # for the indexes.
            "CREATE TABLE IF NOT EXISTS aldi_recommendation_runs (id SERIAL PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES aldi_sessions(id) ON DELETE CASCADE, team VARCHAR(20) NOT NULL, generation INTEGER DEFAULT 1, status VARCHAR(16) DEFAULT 'queued', stage VARCHAR(40), model VARCHAR(80), prompt_version VARCHAR(40), searches INTEGER DEFAULT 0, fetches INTEGER DEFAULT 0, cost_usd FLOAT DEFAULT 0, search_queries JSONB DEFAULT '[]', near_misses JSONB DEFAULT '[]', stats JSONB DEFAULT '{}', error TEXT, started_at TIMESTAMP, finished_at TIMESTAMP, created_at TIMESTAMP DEFAULT NOW())",
            ("CREATE INDEX IF NOT EXISTS ix_aldi_rec_runs_session_team ON aldi_recommendation_runs (session_id, team)",
             _idx("ix_aldi_rec_runs_session_team")),
            "CREATE TABLE IF NOT EXISTS aldi_candidates (id SERIAL PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES aldi_sessions(id) ON DELETE CASCADE, team VARCHAR(20) NOT NULL, url TEXT NOT NULL, url_hash VARCHAR(64) NOT NULL, domain VARCHAR(160), title TEXT, snippet TEXT, source_query TEXT, theme_id VARCHAR(8), fit_score FLOAT, first_run_id INTEGER, verify_status VARCHAR(20) DEFAULT 'pending', facts JSONB DEFAULT '{}', og_image TEXT, discovered_at TIMESTAMP DEFAULT NOW(), verified_at TIMESTAMP, CONSTRAINT uq_aldi_candidates_session_team_url UNIQUE (session_id, team, url_hash))",
            ("CREATE INDEX IF NOT EXISTS ix_aldi_candidates_session_team ON aldi_candidates (session_id, team)",
             _idx("ix_aldi_candidates_session_team")),
            "CREATE TABLE IF NOT EXISTS aldi_recommendations (id SERIAL PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES aldi_recommendation_runs(id) ON DELETE CASCADE, session_id INTEGER NOT NULL REFERENCES aldi_sessions(id) ON DELETE CASCADE, team VARCHAR(20) NOT NULL, position INTEGER DEFAULT 0, candidate_id INTEGER, product_name VARCHAR(300) NOT NULL, retailer VARCHAR(120), retailer_tier VARCHAR(30), url TEXT NOT NULL, price_usd FLOAT, material_family VARCHAR(20), theme_id VARCHAR(8), theme_name VARCHAR(120), evidence JSONB DEFAULT '[]', how_it_matches TEXT, demand_evidence TEXT, verification_status VARCHAR(20), page_title TEXT, thumbnail BYTEA, thumbnail_url TEXT, created_at TIMESTAMP DEFAULT NOW())",
            ("CREATE INDEX IF NOT EXISTS ix_aldi_recs_session_team ON aldi_recommendations (session_id, team)",
             _idx("ix_aldi_recs_session_team")),
            ("CREATE INDEX IF NOT EXISTS ix_aldi_recs_run ON aldi_recommendations (run_id)",
             _idx("ix_aldi_recs_run")),
            "CREATE TABLE IF NOT EXISTS aldi_recommendation_feedback (id SERIAL PRIMARY KEY, recommendation_id INTEGER NOT NULL REFERENCES aldi_recommendations(id) ON DELETE CASCADE, verdict VARCHAR(8) NOT NULL, note TEXT, created_at TIMESTAMP DEFAULT NOW())",
            ("CREATE INDEX IF NOT EXISTS ix_aldi_rec_feedback_rec ON aldi_recommendation_feedback (recommendation_id)",
             _idx("ix_aldi_rec_feedback_rec")),
            "CREATE TABLE IF NOT EXISTS aldi_team_preferences (team VARCHAR(20) PRIMARY KEY, memo TEXT DEFAULT '', price_min FLOAT DEFAULT 15, price_max FLOAT DEFAULT 60, updated_at TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS aldi_preferred_retailers (id SERIAL PRIMARY KEY, name VARCHAR(120) NOT NULL UNIQUE, domain VARCHAR(160), tier VARCHAR(30) NOT NULL, priority VARCHAR(10) DEFAULT 'normal', country VARCHAR(2) DEFAULT 'US', active BOOLEAN DEFAULT TRUE)",
            # Near misses as feedback-able rows (2026-11-04).
            ("ALTER TABLE aldi_recommendations ADD COLUMN IF NOT EXISTS kind VARCHAR(12) DEFAULT 'pick'",
             _col("aldi_recommendations", "kind")),
            ("ALTER TABLE aldi_recommendations ADD COLUMN IF NOT EXISTS fails TEXT",
             _col("aldi_recommendations", "fails")),
            # Phase 5 (2026-11-04): distilled team rules + link re-check.
            ("ALTER TABLE aldi_team_preferences ADD COLUMN IF NOT EXISTS learned_rules TEXT DEFAULT ''",
             _col("aldi_team_preferences", "learned_rules")),
            ("ALTER TABLE aldi_team_preferences ADD COLUMN IF NOT EXISTS distilled_at TIMESTAMP",
             _col("aldi_team_preferences", "distilled_at")),
            ("ALTER TABLE aldi_team_preferences ADD COLUMN IF NOT EXISTS distilled_count INTEGER DEFAULT 0",
             _col("aldi_team_preferences", "distilled_count")),
            ("ALTER TABLE aldi_recommendations ADD COLUMN IF NOT EXISTS link_status VARCHAR(12)",
             _col("aldi_recommendations", "link_status")),
            ("ALTER TABLE aldi_recommendations ADD COLUMN IF NOT EXISTS link_checked_at TIMESTAMP",
             _col("aldi_recommendations", "link_checked_at")),
            # Durable feedback (2026-11-04): survives deleting the report / run /
            # recommendation it came from. Denormalised columns + FK SET NULL.
            ("ALTER TABLE aldi_recommendation_feedback ADD COLUMN IF NOT EXISTS team VARCHAR(20)",
             _col("aldi_recommendation_feedback", "team")),
            ("ALTER TABLE aldi_recommendation_feedback ADD COLUMN IF NOT EXISTS session_id INTEGER",
             _col("aldi_recommendation_feedback", "session_id")),
            ("ALTER TABLE aldi_recommendation_feedback ADD COLUMN IF NOT EXISTS product_name VARCHAR(300)",
             _col("aldi_recommendation_feedback", "product_name")),
            ("ALTER TABLE aldi_recommendation_feedback ADD COLUMN IF NOT EXISTS retailer VARCHAR(120)",
             _col("aldi_recommendation_feedback", "retailer")),
            ("ALTER TABLE aldi_recommendation_feedback ADD COLUMN IF NOT EXISTS url TEXT",
             _col("aldi_recommendation_feedback", "url")),
            ("ALTER TABLE aldi_recommendation_feedback ADD COLUMN IF NOT EXISTS price_usd FLOAT",
             _col("aldi_recommendation_feedback", "price_usd")),
            ("ALTER TABLE aldi_recommendation_feedback ADD COLUMN IF NOT EXISTS material_family VARCHAR(20)",
             _col("aldi_recommendation_feedback", "material_family")),
            ("ALTER TABLE aldi_recommendation_feedback ADD COLUMN IF NOT EXISTS kind VARCHAR(12)",
             _col("aldi_recommendation_feedback", "kind")),
            ("ALTER TABLE aldi_recommendation_feedback ADD COLUMN IF NOT EXISTS fails TEXT",
             _col("aldi_recommendation_feedback", "fails")),
            ("ALTER TABLE aldi_recommendation_feedback ADD COLUMN IF NOT EXISTS theme_name VARCHAR(120)",
             _col("aldi_recommendation_feedback", "theme_name")),
            ("ALTER TABLE aldi_recommendation_feedback ALTER COLUMN recommendation_id DROP NOT NULL",
             "SELECT 1 FROM information_schema.columns WHERE table_name='aldi_recommendation_feedback' "
             "AND column_name='recommendation_id' AND is_nullable='YES'"),
            ("ALTER TABLE aldi_recommendation_feedback DROP CONSTRAINT IF EXISTS aldi_recommendation_feedback_recommendation_id_fkey, "
             "ADD CONSTRAINT aldi_recommendation_feedback_recommendation_id_fkey FOREIGN KEY (recommendation_id) "
             "REFERENCES aldi_recommendations(id) ON DELETE SET NULL",
             "SELECT 1 FROM information_schema.referential_constraints WHERE "
             "constraint_name='aldi_recommendation_feedback_recommendation_id_fkey' AND delete_rule='SET NULL'"),
            # Fill the denormalised columns for feedback saved before this change.
            ("UPDATE aldi_recommendation_feedback f SET team=r.team, session_id=r.session_id, product_name=r.product_name, "
             "retailer=r.retailer, url=r.url, price_usd=r.price_usd, material_family=r.material_family, "
             "kind=COALESCE(r.kind, 'pick'), fails=r.fails, theme_name=r.theme_name "
             "FROM aldi_recommendations r WHERE r.id=f.recommendation_id AND f.team IS NULL",
             "SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM aldi_recommendation_feedback f JOIN aldi_recommendations r "
             "ON r.id=f.recommendation_id WHERE f.team IS NULL)"),
        ]
        for item in migrations:
            if isinstance(item, tuple):
                stmt, guard = item
                # Skip entirely if guard finds it already applied — zero lock acquired
                row = await conn.execute(text(guard))
                if row.fetchone():
                    continue
            else:
                stmt = item
            try:
                await conn.execute(text("SAVEPOINT mig"))
                await conn.execute(text(stmt))
                await conn.execute(text("RELEASE SAVEPOINT mig"))
            except Exception as exc:  # noqa: BLE001 — a failed migration must never block boot
                await conn.execute(text("ROLLBACK TO SAVEPOINT mig"))
                # Log it. Silent rollback here hid a bad enum label for a
                # full deploy cycle (2026-09-14) — the API booted fine and
                # only the downstream seed surfaced the problem.
                import structlog
                structlog.get_logger().warning(
                    "migration_failed", stmt=stmt[:160], error=str(exc)[:300],
                )


async def seed_retailers():
    """Seed the retailers table with all configured sites."""
    from database.models import Retailer, ScrapeTier
    from sqlalchemy import select

    retailers_config = [
        # ── Tier 1: API ─────────────────────────────────────────────────────
        dict(slug="etsy", name="Etsy", base_url="https://www.etsy.com", country="US",
             tier=ScrapeTier.API, adapter_class="scraper.adapters.tier1_api.etsy.EtsyAdapter",
             categories={"storage": "Baskets & Bins", "decor": "Home Decor"}),
        dict(slug="ikea-us", name="IKEA US", base_url="https://www.ikea.com/us/en", country="US",
             tier=ScrapeTier.API, adapter_class="scraper.adapters.tier1_api.ikea.IkeaAdapter",
             categories={"storage": "storage-organisation", "decor": "decoration"}),
        dict(slug="ikea-au", name="IKEA AU", base_url="https://www.ikea.com/au/en", country="AU",
             tier=ScrapeTier.API, adapter_class="scraper.adapters.tier1_api.ikea.IkeaAdapter",
             categories={"storage": "storage-organisation", "decor": "decoration"}),

        # ── Tier 2: HTTP ─────────────────────────────────────────────────────
        dict(slug="crate-and-barrel", name="Crate & Barrel", base_url="https://www.crateandbarrel.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.crate_barrel_firecrawl.CrateBarrelFirecrawlAdapter",
             categories={"storage": "storage-organization", "decor": "decorative-accessories"}),
        dict(slug="world-market", name="World Market", base_url="https://www.worldmarket.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.world_market.WorldMarketAdapter",
             categories={"storage": "storage", "decor": "home-decor"}),
        dict(slug="pottery-barn", name="Pottery Barn", base_url="https://www.potterybarn.com", country="US",
             tier=ScrapeTier.BROWSER, adapter_class="scraper.adapters.tier3_browser.pottery_barn_smartproxy.PotteryBarnSmartproxyAdapter",
             categories={"storage": "storage-organization", "decor": "decorating-accessories"}),
        dict(slug="west-elm", name="West Elm", base_url="https://www.westelm.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.west_elm_firecrawl.WestElmFirecrawlAdapter",
             categories={"storage": "storage-organization", "decor": "decorative-accessories"}),
        dict(slug="williams-sonoma", name="Williams Sonoma", base_url="https://www.williams-sonoma.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.williams_sonoma_firecrawl.WilliamsSonomaFirecrawlAdapter",
             categories={"storage": "kitchen-storage", "decor": "home-decor"}),
        dict(slug="container-store", name="The Container Store", base_url="https://www.containerstore.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.container_store_firecrawl.ContainerStoreFirecrawlAdapter",
             categories={"storage": "kitchen", "decor": "office"}),
        dict(slug="tjmaxx", name="TJ Maxx", base_url="https://tjmaxx.tjx.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.tjmaxx.TJMaxxAdapter",
             categories={"storage": "baskets-storage", "decor": "decorative-accessories"}),
        dict(slug="at-home", name="At Home", base_url="https://www.athome.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.at_home_firecrawl.AtHomeFirecrawlAdapter",
             categories={"storage": "storage-organization", "decor": "home-decor"}),
        dict(slug="meijer", name="Meijer", base_url="https://www.meijer.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.meijer.MeijerAdapter",
             categories={"storage": "home-storage", "decor": "home-decor"}),
        # CSV-only retailer (2026-07-28 user add). No scraper; products
        # populate via /api/retailers/csv-upload. tier=HTTP + empty
        # adapter_class is the current CSV-only convention (nothing in
        # the scraper dispatcher tries to invoke an empty adapter_class).
        dict(slug="uncharted", name="Uncharted", base_url="https://www.uncharted.com/", country="US",
             tier=ScrapeTier.HTTP, adapter_class="",
             categories={}),
        # Additional CSV-only US retailers (2026-07-28). Both Pottery Barn
        # Baby and Pottery Barn Kids sit on potterybarnkids.com — Baby is a
        # sub-section (/baby/) rather than a separate site.
        dict(slug="macys", name="Macy's", base_url="https://www.macys.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="", categories={}),
        dict(slug="marshalls", name="Marshalls", base_url="https://www.marshalls.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="", categories={}),
        dict(slug="pottery-barn-teens", name="Pottery Barn Teens", base_url="https://www.pbteen.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="", categories={}),
        dict(slug="pottery-barn-baby", name="Pottery Barn Baby", base_url="https://www.potterybarnkids.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="", categories={}),
        dict(slug="pottery-barn-kids", name="Pottery Barn Kids", base_url="https://www.potterybarnkids.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="", categories={}),
        dict(slug="next-uk", name="Next UK", base_url="https://www.next.co.uk", country="GB",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.next_uk.NextUKAdapter",
             categories={"storage": "storage-boxes", "decor": "home-accessories"}),
        dict(slug="next-au", name="Next AU", base_url="https://www.next.com.au/en", country="AU",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.next_au.NextAUAdapter",
             categories={"storage": "storage", "decor": "home-decor"}),
        dict(slug="big-w", name="Big W", base_url="https://www.bigw.com.au", country="AU",
             tier=ScrapeTier.BROWSER, adapter_class="scraper.adapters.tier3_browser.big_w.BigWAdapter",
             categories={"storage": "kitchen-storage", "decor": "home-decor"}),
        dict(slug="target-au", name="Target AU", base_url="https://www.target.com.au", country="AU",
             tier=ScrapeTier.BROWSER, adapter_class="scraper.adapters.tier3_browser.target_au.TargetAUAdapter",
             categories={"storage": "storage", "decor": "home-decor"}),
        dict(slug="kmart-au", name="Kmart AU", base_url="https://www.kmart.com.au", country="AU",
             tier=ScrapeTier.BROWSER, adapter_class="scraper.adapters.tier3_browser.kmart_au.KmartAUAdapter",
             categories={"storage": "storage", "decor": "homewares"}),
        dict(slug="house-au", name="House", base_url="https://www.house.com.au", country="AU",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.house_au.HouseAUAdapter",
             categories={"storage": "kitchen-storage", "decor": "home-decor"}),
        dict(slug="reject-shop", name="The Reject Shop", base_url="https://www.rejectshop.com.au", country="AU",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.reject_shop.RejectShopAdapter",
             categories={"storage": "storage", "decor": "homewares"}),
        dict(slug="dusk", name="Dusk", base_url="https://www.dusk.com.au", country="AU",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.dusk.DuskAdapter",
             categories={"decor": "candles"}),
        dict(slug="pottery-barn-au", name="Pottery Barn AU", base_url="https://www.potterybarn.com.au", country="AU",
             tier=ScrapeTier.BROWSER, adapter_class="scraper.adapters.tier3_browser.williams_sonoma_group.WilliamsSonomaGroupAdapter",
             categories={"storage": "storage", "decor": "decorating"}),
        # Howards Storage World closed down ~2020 — domain NXDOMAIN, keeping record but inactive
        dict(slug="howards-storage", name="Howards Storage World", base_url="https://www.howardsstorage.com.au", country="AU",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.howards_storage.HowardsStorageAdapter",
             categories={"storage": "kitchen-pantry", "decor": "home-decor"}),
        dict(slug="david-jones", name="David Jones", base_url="https://www.davidjones.com", country="AU",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.david_jones.DavidJonesAdapter",
             categories={"storage": "storage", "decor": "home-decor"}),
        dict(slug="myer", name="Myer", base_url="https://www.myer.com.au", country="AU",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.myer_firecrawl.MyerFirecrawlAdapter",
             categories={"storage": "storage", "decor": "home-decor"}),
        dict(slug="hm-home", name="H&M Home", base_url="https://www2.hm.com", country="AU",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.hm_home.HMHomeAdapter",
             categories={"storage": "storage", "decor": "home-decor"}),
        dict(slug="officeworks", name="Officeworks", base_url="https://www.officeworks.com.au", country="AU",
             tier=ScrapeTier.BROWSER, adapter_class="scraper.adapters.tier3_browser.officeworks.OfficeworksAdapter",
             categories={"storage": "storage", "decor": "home"}),
        dict(slug="bunnings", name="Bunnings", base_url="https://www.bunnings.com.au", country="AU",
              tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.bunnings_firecrawl.BunningsFirecrawlAdapter",
             categories={"storage": "storage", "decor": "home-decor"}),
        dict(slug="hawkins-ny", name="Hawkins New York", base_url="https://www.hawkinsnewyork.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.hawkins_ny.HawkinsNYAdapter",
             categories={"storage": "kitchen", "decor": "home"}),
        dict(slug="design-stuff", name="Design Stuff", base_url="https://designstuff.com.au", country="AU",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.design_stuff.DesignStuffAdapter",
             categories={"decor": "homewares"}),
        dict(slug="casa-and-beyond", name="Casa and Beyond", base_url="https://casaandbeyond.com.au", country="AU",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.casa_and_beyond.CasaAndBeyondAdapter",
             categories={"decor": "homewares"}),
        dict(slug="oliver-bonas", name="Oliver Bonas", base_url="https://www.oliverbonas.com", country="GB",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.oliver_bonas.OliverBonasAdapter",
             categories={"storage": "storage", "decor": "home"}),
        dict(slug="some-design-store", name="Some Design Store", base_url="https://www.somedesignstore.com", country="AU",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.some_design_store.SomeDesignStoreAdapter",
             categories={"decor": "homewares"}),
        dict(slug="original-home", name="Original Home", base_url="https://originalhome.nl", country="NL",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.original_home.OriginalHomeAdapter",
             categories={"decor": "homewares"}),
        dict(slug="lenox", name="Lenox", base_url="https://www.lenox.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.lenox.LenoxAdapter",
             categories={"storage": "kitchen-storage", "decor": "home-decor"}),
        dict(slug="cailini-coastal", name="Cailini Coastal", base_url="https://cailinicoastal.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.cailini_coastal.CailiniCoastalAdapter",
             categories={"decor": "home-decor"}),
        dict(slug="bloomingville", name="Bloomingville", base_url="https://www.bloomingville.us", country="US",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.bloomingville.BloomingvilleAdapter",
             categories={"storage": "storage", "decor": "decoration"}),
        dict(slug="swell", name="S'well", base_url="https://www.swell.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.swell.SwellAdapter",
             categories={"storage": "bottles-bags"}),
        dict(slug="mudpie-usa-store", name="Mud Pie USA Store", base_url="https://mudpieusastore.shop", country="US",
             tier=ScrapeTier.BROWSER, adapter_class="scraper.adapters.tier3_browser.mudpie_usa_store_smartproxy.MudPieUSAStoreAdapter",
             categories={"decor": "home-decor", "storage": "kitchen"}),
        dict(slug="dw-home", name="DW Home Candles", base_url="https://www.dwhome.com", country="US",
             tier=ScrapeTier.HTTP, adapter_class="scraper.adapters.tier2_http.dw_home.DWHomeAdapter",
             categories={"decor": "candles"}),

        # ── Tier 3: Browser ──────────────────────────────────────────────────
        dict(slug="wayfair", name="Wayfair", base_url="https://www.wayfair.com", country="US",
             tier=ScrapeTier.API, adapter_class="scraper.adapters.tier1_api.wayfair_apify.WayfairApifyAdapter",
             categories={"storage": "storage-organization", "decor": "decorative-accessories"}),
        dict(slug="anthropologie", name="Anthropologie", base_url="https://www.anthropologie.com", country="US",
             tier=ScrapeTier.API,
             adapter_class="scraper.adapters.tier1_api.anthropologie_apify.AnthropologieApifyAdapter",
             categories={"decor": "home-catalog", "new": "new-home"}),
        dict(slug="target-us", name="Target US", base_url="https://www.target.com", country="US",
             tier=ScrapeTier.API,
             adapter_class="scraper.adapters.tier1_api.target_apify.TargetApifyAdapter",
             categories={"decor": "home-decor", "storage": "storage-organization"}),
        dict(slug="amazon-us", name="Amazon US", base_url="https://www.amazon.com", country="US",
             tier=ScrapeTier.API,
             adapter_class="scraper.adapters.tier1_api.amazon_apify.AmazonApifyAdapter",
             categories={"decor": "home-decor", "storage": "storage-organization"}),
        dict(slug="walmart-us", name="Walmart US", base_url="https://www.walmart.com", country="US",
             tier=ScrapeTier.API,
             adapter_class="scraper.adapters.tier1_api.walmart_apify.WalmartApifyAdapter",
             categories={"decor": "home-decor", "storage": "storage-organization"}),
        dict(slug="temu", name="Temu", base_url="https://www.temu.com", country="US",
             tier=ScrapeTier.BROWSER, adapter_class="scraper.adapters.tier3_browser.temu.TemuAdapter",
             categories={"storage": "home-storage", "decor": "home-decor"}),
    ]

    async with AsyncSessionLocal() as session:
        for config in retailers_config:
            result = await session.execute(
                select(Retailer).where(Retailer.slug == config["slug"])
            )
            existing = result.scalar_one_or_none()
            if existing is None:
                session.add(Retailer(**config))
            else:
                # Always sync mutable fields so fixes to db.py take effect on restart
                for key in ("base_url", "tier", "adapter_class", "categories", "name", "country"):
                    if key in config:
                        setattr(existing, key, config[key])
        await session.commit()

    # Classify retailers into market segments — idempotent. Only sets
    # market_segment if it's currently NULL, so operator changes via the
    # admin UI aren't clobbered on restart. See RETAILER_SEGMENT_MAP.
    await seed_csv_retailers()
    await classify_retailer_segments()


# ── Retailer segmentation (2026-08-08) ────────────────────────────────────────
#
# Buyer-supplied classification: Luxury / Middle / Mass. Segments trend
# analysis runs by tier — a trend in Luxury this week is a leading
# indicator for Mass adoption 6-12 months later.
#
# Match strategy: exact match on Retailer.name (case-insensitive), then
# a case-insensitive prefix match as fallback (handles minor drift like
# "Mud Pie" (mapping) vs "Mud Pie USA Store" (DB row)). Retailers that
# don't match anything stay NULL — surfaced on the admin UI so operators
# can classify one-click.

# CSV-fed retailers (2026-09-14). Products for these arrive via the CSV
# upload — there is no scraper. Seeded insert-only: if the slug already
# exists nothing is touched, so operator edits (segment, active flag) are
# never clobbered on restart. Buyers add further retailers through the
# Retailers page ("Add retailer"), which uses the same tier/adapter.
#
# Source: buyer's "Retailers - Sheet94.csv". Zara Home's URL in the sheet
# was the text "WorldWide - Zara Home"; substituted the real domain.
CSV_FED_RETAILERS: list[dict] = [
    dict(slug="zara-home",         name="Zara Home",          base_url="https://www.zarahome.com",          country="GB", market_segment="middle"),
    dict(slug="alessi",            name="Alessi",             base_url="https://alessi.com",                country="EU", market_segment="luxury"),
    dict(slug="ralph-lauren",      name="Ralph Lauren",       base_url="https://www.ralphlauren.com.au",    country="AU", market_segment="luxury"),
    dict(slug="addison-ross",      name="Addison Ross",       base_url="https://www.addisonross.com",       country="GB", market_segment="luxury"),
    dict(slug="aerin",             name="Aerin",              base_url="https://www.aerin.com",             country="US", market_segment="luxury"),
    dict(slug="mcgee-and-co",      name="McGee & Co.",        base_url="https://www.mcgeeandco.com",        country="US", market_segment="luxury"),
    dict(slug="lulu-and-georgia",  name="Lulu and Georgia",   base_url="https://www.luluandgeorgia.com",    country="US", market_segment="luxury"),
    dict(slug="the-white-company", name="The White Company",  base_url="https://www.thewhitecompany.com",   country="GB", market_segment="luxury"),
    dict(slug="jonathan-adler",    name="Jonathan Adler",     base_url="https://www.jonathanadler.com",     country="US", market_segment="luxury"),
    dict(slug="soho-home",         name="Soho Home",          base_url="https://www.sohohome.com",          country="GB", market_segment="luxury"),
    dict(slug="ferm-living",       name="ferm LIVING",        base_url="https://fermliving.com",            country="EU", market_segment="luxury"),
    dict(slug="coco-republic",     name="Coco Republic",      base_url="https://www.cocorepublic.com.au",   country="AU", market_segment="luxury"),
    dict(slug="aura-home",         name="Aura Home",          base_url="https://www.aurahome.com.au",       country="AU", market_segment="luxury"),
    dict(slug="maison-balzac",     name="Maison Balzac",      base_url="https://maisonbalzac.com",          country="AU", market_segment="luxury"),
    dict(slug="liberty-london",    name="Liberty London",     base_url="https://www.libertylondon.com",     country="GB", market_segment="luxury"),
    dict(slug="oka",               name="OKA",                base_url="https://www.oka.com",               country="GB", market_segment="luxury"),
    dict(slug="cox-and-cox",       name="Cox & Cox",          base_url="https://www.coxandcox.co.uk",       country="GB", market_segment="luxury"),
    dict(slug="nordic-nest",       name="Nordic Nest",        base_url="https://www.nordicnest.com",        country="EU", market_segment="luxury"),
    dict(slug="broste-copenhagen", name="Broste Copenhagen",  base_url="https://www.brostecopenhagen.com",  country="EU", market_segment="luxury"),
    dict(slug="terrain",           name="Terrain",            base_url="https://www.shopterrain.com",       country="US", market_segment="luxury"),
    dict(slug="juliska",           name="Juliska",            base_url="https://juliska.com",               country="US", market_segment="luxury"),
    dict(slug="simon-pearce",      name="Simon Pearce",       base_url="https://www.simonpearce.com",       country="US", market_segment="luxury"),
    dict(slug="fenton-and-fenton", name="Fenton & Fenton",    base_url="https://fentonandfenton.com.au",    country="AU", market_segment="luxury"),
    dict(slug="dinosaur-designs",  name="Dinosaur Designs",   base_url="https://dinosaurdesigns.com.au",    country="AU", market_segment="luxury"),
    dict(slug="mud-australia",     name="Mud Australia",      base_url="https://mudaustralia.com",          country="AU", market_segment="luxury"),
]


async def seed_aldi_recommender() -> None:
    """Seed the ALDI recommender's reference rows (Phase 3, 2026-11-01):
    the tiered preferred-retailer list from the buying prompt, and one
    preferences row per team. Idempotent — only missing rows are added, so
    edits made in the UI survive restarts."""
    from sqlalchemy import select
    from analysis.aldi_recommender import PREFERRED_RETAILERS, TEAMS
    from database.models import AldiPreferredRetailer, AldiTeamPreference
    async with AsyncSessionLocal() as session:
        existing = set((await session.execute(select(AldiPreferredRetailer.name))).scalars().all())
        added = 0
        for r in PREFERRED_RETAILERS:
            if r["name"] in existing:
                continue
            session.add(AldiPreferredRetailer(name=r["name"], domain=r.get("domain"), tier=r["tier"],
                                              priority=r.get("priority", "normal"), country=r.get("country", "US"),
                                              active=True))
            added += 1
        for team in TEAMS:
            if await session.get(AldiTeamPreference, team) is None:
                session.add(AldiTeamPreference(team=team, memo="", price_min=15.0, price_max=60.0))
        await session.commit()
        if added:
            import structlog
            structlog.get_logger().info("aldi_recommender_seeded", retailers_added=added)


async def seed_csv_retailers() -> None:
    """Insert any CSV_FED_RETAILERS whose slug isn't present yet. Never
    updates existing rows. Failures are logged per-row and never block
    startup — a bad enum migration should surface in logs, not crash the API."""
    from database.models import Retailer, ScrapeTier
    from sqlalchemy import select
    import structlog
    log = structlog.get_logger()

    async with AsyncSessionLocal() as session:
        existing = set((await session.execute(select(Retailer.slug))).scalars().all())
        added: list[str] = []
        for cfg in CSV_FED_RETAILERS:
            if cfg["slug"] in existing:
                continue
            try:
                session.add(Retailer(
                    **cfg,
                    tier=ScrapeTier.CSV,
                    adapter_class="csv",
                    is_active=True,
                    categories={},
                ))
                await session.flush()
                added.append(cfg["slug"])
            except Exception as exc:  # noqa: BLE001 — log and keep going
                await session.rollback()
                log.error("csv_retailer_seed_failed", slug=cfg["slug"], error=str(exc))
        await session.commit()
        if added:
            log.info("csv_retailers_seeded", count=len(added), slugs=added)


RETAILER_SEGMENT_MAP: dict[str, str] = {
    # Luxury
    "Bloomingville": "luxury",
    "Cailini Coastal": "luxury",
    "Casa and Beyond": "luxury",
    "David Jones": "luxury",
    "Hawkins New York": "luxury",
    "Lenox": "luxury",
    "Oliver Bonas": "luxury",
    "Williams Sonoma": "luxury",
    # Middle
    "Anthropologie": "middle",
    "Crate & Barrel": "middle",
    "Design Stuff": "middle",
    "Dusk": "middle",
    "Etsy": "middle",
    "H&M Home": "middle",
    "Howards Storage World": "middle",
    "Macy's": "middle",
    "Mud Pie": "middle",
    "Myer": "middle",
    "Next AU": "middle",
    "Next UK": "middle",
    "Original Home": "middle",
    "Pottery Barn": "middle",
    "Pottery Barn AU": "middle",
    "Pottery Barn Baby": "middle",
    "Pottery Barn Kids": "middle",
    "Pottery Barn Teens": "middle",
    "S'well": "middle",
    "Some Design Store": "middle",
    "The Container Store": "middle",
    "Uncharted": "middle",
    "Wayfair": "middle",
    "West Elm": "middle",
    "World Market": "middle",
    # Mass
    "Amazon US": "mass",
    "At Home": "mass",
    "Big W": "mass",
    "Bunnings": "mass",
    "DW Home Candles": "mass",
    "House": "mass",
    "IKEA AU": "mass",
    "IKEA US": "mass",
    "Kmart AU": "mass",
    "Marshalls": "mass",
    "Meijer": "mass",
    "Officeworks": "mass",
    "Target AU": "mass",
    "Target US": "mass",
    "Temu": "mass",
    "The Reject Shop": "mass",
    "TJ Maxx": "mass",
    "Walmart US": "mass",
}


async def classify_retailer_segments() -> dict:
    """Assign market_segment to Retailer rows from RETAILER_SEGMENT_MAP.

    Only writes when market_segment IS NULL — preserves operator overrides
    made through the admin UI. Returns a summary dict for logging.
    """
    from database.models import Retailer
    from sqlalchemy import select  # imported locally, matching seed_retailers pattern

    async with AsyncSessionLocal() as session:
        result = await session.execute(select(Retailer))
        retailers = result.scalars().all()

        # Case-insensitive index of mapping keys.
        by_lower = {name.lower(): seg for name, seg in RETAILER_SEGMENT_MAP.items()}

        matched = 0
        already_set = 0
        unclassified: list[str] = []
        for r in retailers:
            if r.market_segment:
                already_set += 1
                continue
            name_lc = r.name.lower()
            # Exact case-insensitive match.
            seg = by_lower.get(name_lc)
            if not seg:
                # Fallback: prefix match — 'mud pie' matches 'mud pie usa store'
                for k, v in by_lower.items():
                    if name_lc.startswith(k):
                        seg = v
                        break
            if not seg:
                # And the reverse — 'mud pie' in the DB, 'mud pie usa store' in mapping
                for k, v in by_lower.items():
                    if k.startswith(name_lc):
                        seg = v
                        break
            if seg:
                r.market_segment = seg
                matched += 1
            else:
                unclassified.append(r.name)
        await session.commit()
    import structlog
    structlog.get_logger().info(
        "retailer_segments_classified",
        matched=matched, already_set=already_set,
        unclassified_count=len(unclassified),
        unclassified=unclassified[:20],
    )
    return {"matched": matched, "already_set": already_set,
            "unclassified": unclassified}
