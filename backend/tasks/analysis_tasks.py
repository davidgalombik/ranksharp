"""Celery tasks for AI product analysis and trend generation."""
import asyncio
from datetime import datetime, timedelta
from sqlalchemy import select, create_engine
from tasks.celery_app import app
from config import settings
from database.models import Product, ProductAttributes, ScrapeStatus
import structlog

log = structlog.get_logger()
engine = create_engine(settings.database_url_sync)


def _get_session():
    from sqlalchemy.orm import sessionmaker
    return sessionmaker(bind=engine)()


@app.task(bind=True, max_retries=3, queue="analysis", rate_limit="60/m",
          soft_time_limit=120, time_limit=150)
def analyse_product(self, product_id: int):
    """Run vision + NLP + embedding analysis on a single product."""
    from celery.exceptions import SoftTimeLimitExceeded
    session = _get_session()
    try:
        product = session.get(Product, product_id)
        if not product:
            return

        product.analysis_status = ScrapeStatus.RUNNING
        session.commit()

        try:
            result = asyncio.run(_analyse(product))

            # Upsert ProductAttributes
            existing = session.execute(
                select(ProductAttributes).where(ProductAttributes.product_id == product_id)
            ).scalar_one_or_none()

            if existing:
                for k, v in result.items():
                    setattr(existing, k, v)
                existing.updated_at = datetime.utcnow()
            else:
                attrs = ProductAttributes(product_id=product_id, **result)
                session.add(attrs)

            product.analysis_status = ScrapeStatus.SUCCESS
            product.analysed_at = datetime.utcnow()
            session.commit()
            return {"status": "success", "product_id": product_id}

        except SoftTimeLimitExceeded:
            log.warning("analysis_timeout", product_id=product_id)
            product.analysis_status = ScrapeStatus.FAILED
            session.commit()
            return {"status": "timeout", "product_id": product_id}

        except Exception as exc:
            log.error("analysis_failed", product_id=product_id, error=str(exc))
            product.analysis_status = ScrapeStatus.FAILED
            session.commit()
            raise self.retry(exc=exc, countdown=60)

    finally:
        session.close()


async def _analyse(product: Product) -> dict:
    """Run all three analysis steps concurrently where possible."""
    from analysis.vision import VisionAnalyser
    from analysis.nlp import NLPExtractor
    from analysis.embeddings import EmbeddingGenerator

    vision = VisionAnalyser()
    nlp = NLPExtractor()
    embedder = EmbeddingGenerator()

    try:
        # Vision + NLP can run concurrently
        vision_result, nlp_result = await asyncio.gather(
            vision.analyse_product(product.image_urls or []),
            nlp.extract(product.name, product.description or "", product.raw_attributes or {}),
        )

        # Embedding uses both results
        embedding = await embedder.generate(
            product.name,
            product.description or "",
            vision_result,
            nlp_result,
        )
    finally:
        # Close the Anthropic clients while the event loop is still alive so
        # their httpx connections don't get torn down on a closed loop.
        await vision.aclose()
        await nlp.aclose()

    v = vision_result or {}
    n = nlp_result or {}

    # Merge style_tags from both sources
    style_tags = list(set(v.get("style_tags", []) + n.get("style_tags", [])))

    # Normalise non-committal AI responses so they fall into useful filter buckets.
    # Without this, products end up filed as "unknown"/"any" and never match any
    # filter. Season "unknown" becomes "all-season" (i.e. works year-round);
    # room "unknown"/"any" becomes "multiple" (i.e. fits anywhere). Claude's
    # string for "I don't know" is truthy so we can't rely on the `or` fallback
    # to the NLP result either — we coerce here instead.
    def _season(val):
        if not val: return None
        s = str(val).strip().lower()
        if s in ("unknown", "null", ""): return "all-season"
        return s

    def _room(val):
        if not val: return None
        r = str(val).strip().lower()
        if r in ("unknown", "any", "null", ""): return "multiple"
        return r

    season = _season(v.get("season")) or _season(n.get("season")) or "all-season"
    room = _room(v.get("room")) or _room(n.get("room")) or "multiple"

    return {
        "colours": v.get("colours", []),
        "colour_hex": v.get("colour_hex", []),
        "shape": v.get("shape"),
        "size_descriptor": v.get("size_descriptor") or (n.get("size_mentions") or [None])[0],
        "finish": v.get("finish"),
        "style_tags": style_tags,
        "materials": n.get("materials", []),
        "patterns": n.get("patterns", []),
        "fragrance": (n.get("fragrance") or "")[:500] or None,
        "season": season,
        "occasion": n.get("occasion"),
        "room": room,
        "function_tags": n.get("function_tags", []),
        "embedding": embedding,
        "vision_confidence": v.get("confidence"),
        "nlp_confidence": n.get("confidence"),
    }


@app.task(queue="analysis")
def analyse_pending_products(retailer_id: int | None = None):
    """Queue analysis for every product that has never been analysed (or previously failed).

    Args:
        retailer_id: If supplied, only products for that retailer are queued.
                     If None, all retailers are included.
    """
    session = _get_session()
    try:
        from database.models import Product
        from sqlalchemy import select

        # Only analyse ACTIVE products — Historical (deactivated) products
        # shouldn't consume Claude tokens.
        q = select(Product).where(
            Product.is_active == True,
            Product.analysis_status.in_([ScrapeStatus.PENDING, ScrapeStatus.FAILED]),
        )
        if retailer_id is not None:
            q = q.where(Product.retailer_id == retailer_id)

        products = session.execute(q).scalars().all()

        for product in products:
            analyse_product.delay(product.id)

        log.info(
            "analyse_pending_queued",
            count=len(products),
            retailer_id=retailer_id,
        )
        return {"queued": len(products), "retailer_id": retailer_id}
    finally:
        session.close()


@app.task(bind=True, queue="reports")
def run_trend_analysis_task(self):
    """Run the trend clustering and report generation (manual trigger only)."""
    asyncio.run(_run_trend_analysis(self))


@app.task(bind=True, queue="reports")
def regenerate_trend_analysis_task(self, market_segment: str = None):
    """Re-run trend analysis adding a new generation (Try Again).
    If market_segment is provided ('luxury' / 'middle' / 'mass'), scopes
    the run to that tier. Otherwise runs legacy unsegmented mode."""
    asyncio.run(_run_trend_analysis(self, market_segment=market_segment))


@app.task(bind=True, queue="reports")
def regenerate_trend_analysis_all_segments_task(self):
    """Run Luxury → Middle → Mass sequentially. Each tier is a separate
    Claude analysis (~5 min each). Sequential (not parallel) to keep
    the progress bar honest and avoid concurrent-Claude rate limiting."""
    for i, segment in enumerate(("luxury", "middle", "mass"), 1):
        try:
            self.update_state(state="PROGRESS",
                              meta={"pct": (i - 1) * 33,
                                    "step": f"Running {segment.title()} tier ({i}/3)…"})
        except Exception:
            pass
        asyncio.run(_run_trend_analysis(self, market_segment=segment))


async def _run_trend_analysis(task, market_segment: str = None):
    """Run the design-first trend engine that produces single-dimension
    trends (specific colour / material / pattern / style / seasonal
    signals). market_segment scopes to a tier when provided."""
    from database.db import AsyncSessionLocal, async_engine
    from analysis.design_trend_engine import DesignTrendEngine

    await async_engine.dispose()

    async with AsyncSessionLocal() as session:
        engine_instance = DesignTrendEngine(session, task=task)
        report = await engine_instance.regenerate_analysis(market_segment=market_segment)
        if report:
            log.info(
                "trend_analysis_complete",
                report_id=report.id,
                generation_count=report.generation_count,
                trends=len(report.trend_ids),
                market_segment=market_segment or "unsegmented",
            )


@app.task(bind=True, queue="reports")
def run_fragrance_trend_analysis_task(self, market_segment: str = None):
    """Start a NEW fragrance analysis run on the current catalogue snapshot.
    Each fresh run gets its own utcnow() timestamp. Manual trigger only —
    fragrance is not scheduled, buyers kick it off after a scrape.
    market_segment scopes to a tier when provided."""
    asyncio.run(_run_fragrance_trend_analysis(self, fresh_run=True, market_segment=market_segment))


@app.task(bind=True, queue="reports")
def regenerate_fragrance_trend_analysis_task(self, market_segment: str = None):
    """Try Again: append a new generation to the LATEST existing run so the
    buyer gets Claude's second attempt against the same catalogue snapshot."""
    asyncio.run(_run_fragrance_trend_analysis(self, fresh_run=False, market_segment=market_segment))


@app.task(bind=True, queue="reports")
def run_fragrance_trend_analysis_all_segments_task(self):
    """Fresh run across all 3 tiers, sequential."""
    for i, segment in enumerate(("luxury", "middle", "mass"), 1):
        try:
            self.update_state(state="PROGRESS",
                              meta={"pct": (i - 1) * 33,
                                    "step": f"Running {segment.title()} tier ({i}/3)…"})
        except Exception:
            pass
        asyncio.run(_run_fragrance_trend_analysis(self, fresh_run=True, market_segment=segment))


@app.task(bind=True, queue="reports")
def regenerate_fragrance_trend_analysis_all_segments_task(self):
    """Try Again across all 3 tiers, sequential."""
    for i, segment in enumerate(("luxury", "middle", "mass"), 1):
        try:
            self.update_state(state="PROGRESS",
                              meta={"pct": (i - 1) * 33,
                                    "step": f"Running {segment.title()} tier ({i}/3)…"})
        except Exception:
            pass
        asyncio.run(_run_fragrance_trend_analysis(self, fresh_run=False, market_segment=segment))


@app.task(bind=True, queue="reports")
def run_instore_trend_analysis_task(self, months_window=None, country=None, retailer=None, month=None):
    """Run the in-store catalogue trend clustering + report generation.

    `months_window`: None = all uploaded shelf photos ever; integer
    N = calendar-month horizon (see engine _month_range).
    `country`: None = mixed across every country; 'US' / 'AU' scopes
    to shelf photos tagged with that country.
    `retailer`: None = every retailer in scope; a name scopes to a
    single store walk.
    """
    asyncio.run(_run_instore_trend_analysis(
        self, months_window=months_window, country=country, retailer=retailer, month=month,
    ))


@app.task(bind=True, queue="reports")
def regenerate_instore_trend_analysis_task(self, months_window=None, country=None, retailer=None, month=None):
    """Append a new generation to the current in-store trend report (Try Again)."""
    asyncio.run(_run_instore_trend_analysis(
        self, months_window=months_window, country=country, retailer=retailer, month=month,
    ))


async def _run_instore_trend_analysis(task, months_window=None, country=None, retailer=None, month=None):
    from database.db import AsyncSessionLocal, async_engine
    from analysis.instore_trend_engine import InStoreTrendEngine

    await async_engine.dispose()

    async with AsyncSessionLocal() as session:
        engine_instance = InStoreTrendEngine(session, task=task)
        report = await engine_instance.regenerate_analysis(
            months_window=months_window, country=country, retailer=retailer, month=month,
        )
        if report:
            log.info(
                "instore_trend_analysis_complete",
                report_id=report.id,
                generation_count=report.generation_count,
                trends=len(report.trend_ids),
                months_window=months_window,
                country=country,
                retailer=retailer,
            )


@app.task(bind=True, queue="reports")
def reselect_instore_examples_task(self):
    """Re-pick example photos for every in-store trend Set with the
    attribute-matched shortlist and the vision check (2026-12-29 / 12-30)."""
    async def _run():
        from database.db import AsyncSessionLocal, async_engine
        from analysis.instore_examples import reselect_examples
        from database.models import InStoreTrend
        from sqlalchemy import select as sa_select
        await async_engine.dispose()
        async with AsyncSessionLocal() as session:
            trends = (await session.execute(sa_select(InStoreTrend))).scalars().all()
            return await reselect_examples(session, trends)
    return asyncio.run(_run())


@app.task(queue="analysis")
def backfill_product_embeddings(force: bool = False):
    """Walk every analysed online Product and refresh its embedding via Voyage,
    in batches of 128. One Voyage API call per batch. Use this after switching
    from the placeholder keyword-embedding scheme to voyage-3."""
    from analysis.embeddings import embed_batch_sync, _build_embedding_text, VOYAGE_BATCH_SIZE
    session = _get_session()
    try:
        q = (session.query(Product, ProductAttributes)
             .join(ProductAttributes, ProductAttributes.product_id == Product.id)
             .filter(Product.is_active == True))
        if not force:
            q = q.filter(ProductAttributes.embedding.is_(None))
        rows = q.all()
        log.info("backfill_product_embeddings_start",
                 count=len(rows), force=force)
        done = 0
        for start in range(0, len(rows), VOYAGE_BATCH_SIZE):
            batch = rows[start:start + VOYAGE_BATCH_SIZE]
            texts = [
                _build_embedding_text(
                    p.name, p.description or "",
                    vision_attrs={
                        "colours": pa.colours, "style_tags": pa.style_tags,
                        "shape": pa.shape, "finish": pa.finish,
                    },
                    nlp_attrs={
                        "materials": pa.materials, "patterns": pa.patterns,
                        "function_tags": pa.function_tags,
                        "fragrance": pa.fragrance, "room": pa.room,
                    },
                )
                for p, pa in batch
            ]
            embeddings = embed_batch_sync(texts)
            for (p, pa), emb in zip(batch, embeddings):
                if emb is not None:
                    pa.embedding = emb
                    pa.updated_at = datetime.utcnow()
                    done += 1
            session.commit()
            log.info("backfill_product_embeddings_progress",
                     done=done, total=len(rows))
        log.info("backfill_product_embeddings_done",
                 done=done, total=len(rows))
        return {"embedded": done, "total": len(rows), "force": force}
    finally:
        session.close()


@app.task(queue="reports")
def backfill_instore_recommendations_task():
    """For every trend in the latest InStoreTrendReport, compute online product
    recommendations using the trend's example items' embeddings as a proxy
    for the cluster centroid. Idempotent — replaces existing recommendations."""
    asyncio.run(_backfill_instore_recommendations())


async def _backfill_instore_recommendations():
    from database.db import AsyncSessionLocal, async_engine
    from database.models import (
        InStoreTrendReport, InStoreTrend, InStoreTrendRecommendation,
    )
    from analysis.instore_trend_engine import (
        RECOMMENDATION_THRESHOLD, RECOMMENDATIONS_PER_TREND,
    )
    from analysis.embeddings import embed_text_sync
    from sqlalchemy import select, desc, delete, text as sa_text
    import numpy as np

    await async_engine.dispose()
    async with AsyncSessionLocal() as session:
        report = (await session.execute(
            select(InStoreTrendReport).order_by(desc(InStoreTrendReport.week_start)).limit(1)
        )).scalar_one_or_none()
        if not report or not report.trend_ids:
            log.warning("backfill_recs_no_report")
            return {"trends": 0, "recommendations": 0}

        trends = (await session.execute(
            select(InStoreTrend).where(InStoreTrend.id.in_(report.trend_ids))
        )).scalars().all()

        total_recs = 0
        for trend in trends:
            await session.execute(
                delete(InStoreTrendRecommendation).where(
                    InStoreTrendRecommendation.trend_id == trend.id
                )
            )
            # Build search vector from trend's dominant attributes (clean
            # signal, mirrors what the engine does at generation time).
            parts: list[str] = []
            if trend.name:
                parts.append(trend.name)
            for attr in ("dominant_colours", "dominant_materials",
                         "dominant_patterns", "dominant_styles", "dominant_taxonomy"):
                vals = getattr(trend, attr, None) or []
                if vals:
                    parts.append(" ".join(vals))
            text = " | ".join(p for p in parts if p)
            if not text.strip():
                continue
            raw = embed_text_sync(text)
            if raw is None:
                continue
            emb = np.array(raw, dtype=np.float32)
            norm = np.linalg.norm(emb)
            if norm == 0:
                continue
            emb = emb / norm

            max_distance = 1.0 - RECOMMENDATION_THRESHOLD
            vec_literal = "[" + ",".join(f"{x:.6f}" for x in emb.tolist()) + "]"
            result = await session.execute(
                sa_text(
                    "SELECT p.id, (pa.embedding <=> CAST(:vec AS vector)) AS distance "
                    "FROM products p "
                    "JOIN product_attributes pa ON pa.product_id = p.id "
                    "WHERE p.is_active = TRUE "
                    "  AND pa.embedding IS NOT NULL "
                    "  AND (pa.embedding <=> CAST(:vec AS vector)) <= :max_dist "
                    "ORDER BY distance ASC "
                    "LIMIT :limit"
                ),
                {"vec": vec_literal, "max_dist": max_distance,
                 "limit": RECOMMENDATIONS_PER_TREND},
            )
            rows = result.all()
            log.info(
                "backfill_recs_trend",
                trend_id=trend.id, name=trend.name, matches=len(rows),
                top_sim=(1.0 - float(rows[0][1])) if rows else None,
            )
            for rank, (product_id, distance) in enumerate(rows):
                similarity = max(0.0, 1.0 - float(distance))
                session.add(InStoreTrendRecommendation(
                    trend_id=trend.id,
                    product_id=product_id,
                    similarity=similarity,
                    rank=rank,
                ))
                total_recs += 1

        await session.commit()
        log.info("backfill_recs_done", trends=len(trends), recommendations=total_recs)
        return {"trends": len(trends), "recommendations": total_recs}


async def _run_fragrance_trend_analysis(task, fresh_run: bool = False, market_segment: str = None):
    from database.db import AsyncSessionLocal, async_engine
    from analysis.fragrance_trend_engine import FragranceTrendEngine

    await async_engine.dispose()

    async with AsyncSessionLocal() as session:
        engine_instance = FragranceTrendEngine(session, task=task)
        report = await engine_instance.regenerate_analysis(
            fresh_run=fresh_run, market_segment=market_segment,
        )
        if report:
            log.info(
                "fragrance_analysis_complete",
                report_id=report.id,
                generation_count=report.generation_count,
                trends=len(report.trend_ids),
                fresh_run=fresh_run,
                market_segment=market_segment or "unsegmented",
            )


@app.task(queue="analysis")
def reset_stuck_analyses():
    """
    Reset products stuck in RUNNING back to PENDING so they get retried.
    A product is considered stuck if it has been RUNNING for more than 10 minutes.
    Runs periodically via Celery beat.
    """
    session = _get_session()
    try:
        cutoff = datetime.utcnow() - timedelta(minutes=10)
        stuck = session.execute(
            select(Product).where(
                Product.analysis_status == ScrapeStatus.RUNNING,
                Product.analysed_at == None,  # noqa: E711
            )
        ).scalars().all()

        reset_ids = []
        for product in stuck:
            product.analysis_status = ScrapeStatus.PENDING
            reset_ids.append(product.id)

        if reset_ids:
            session.commit()
            log.warning("stuck_analyses_reset", count=len(reset_ids), product_ids=reset_ids[:10])
            for pid in reset_ids:
                analyse_product.delay(pid)

        return {"reset": len(reset_ids)}
    finally:
        session.close()
