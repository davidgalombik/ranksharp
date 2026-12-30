"""In-store Trend Report API routes.

Parallel to api/routes/reports.py (Online Products trends) but reads from
the InStoreTrend / InStoreTrendReport tables. Source data is the In-store
Products catalogue (InStoreCatalogueItem rows), not the Online Products
table.
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, desc, delete, func
from sqlalchemy.ext.asyncio import AsyncSession
from database.db import get_db
from database.models import (
    InStoreTrendReport, InStoreTrend, InStoreTrendExample,
    InStoreTrendRecommendation, TrendStatus,
    InStoreCatalogueItem, InStoreCatalogueImage,
    Product, Retailer,
)
from pydantic import BaseModel
from datetime import datetime
from typing import Optional

router = APIRouter()


class InStoreTrendExampleItemOut(BaseModel):
    id: int
    product_name: str
    category: Optional[str] = None
    subcategory: Optional[str] = None
    product_segment: Optional[str] = None
    image_id: int
    has_crop: bool
    retailer: Optional[str] = None


class InStoreTrendRecommendationOut(BaseModel):
    product_id: int
    name: str
    retailer_name: Optional[str] = None
    retailer_slug: Optional[str] = None
    url: str
    price: Optional[float] = None
    currency: str = "USD"
    primary_image_url: Optional[str] = None
    similarity: float
    is_best_seller: bool = False


class InStoreTrendOut(BaseModel):
    id: int
    name: str
    description: str
    rationale: str
    category: str
    status: str
    # Buyer-voice momentum for this store walk: emerging | noted |
    # prominent | strong_focus | shifting. None on legacy trends.
    momentum: Optional[str] = None
    item_count: int
    momentum_pct: Optional[float] = None
    dominant_colours: list[str]
    dominant_materials: list[str]
    dominant_patterns: list[str]
    dominant_styles: list[str]
    dominant_taxonomy: list[str]
    examples: list[InStoreTrendExampleItemOut] = []
    recommendations: list[InStoreTrendRecommendationOut] = []
    # Count of image-qualified recommendations stored for this trend.
    # Populates the "View all N recommended products" button label.
    total_recommendation_count: int = 0
    # Products Claude named as proof of the trend (2026-12-29). None = the
    # trend predates this (not asked); 0 = Claude could not back it.
    evidence_count: Optional[int] = None
    # How the photos were chosen; explains an empty card (2026-12-30).
    example_check: Optional[dict] = None


class InStoreReportOut(BaseModel):
    id: int
    week_start: datetime
    title: str
    summary: str
    total_items_analysed: int
    trend_count: int
    # Horizon + country of the Set currently in view. NULL = all time /
    # all countries. Rendered in the header so buyers always know what
    # was analysed.
    months_window: Optional[int] = None
    period_month: Optional[str] = None
    country: Optional[str] = None
    retailer: Optional[str] = None
    # When the Set in view was actually run (min created_at of its trends).
    # The report row's created_at is the WEEK's first run, which is the
    # wrong date once Sets from many days share a report. (2026-09-28)
    set_run_at: Optional[datetime] = None
    rising_trends: list[InStoreTrendOut]
    new_trends: list[InStoreTrendOut]
    declining_trends: list[InStoreTrendOut]
    all_trends: list[InStoreTrendOut]
    created_at: datetime

    class Config:
        from_attributes = True


@router.get("/", response_model=list[InStoreReportOut])
async def list_reports(limit: int = 10, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(InStoreTrendReport).order_by(desc(InStoreTrendReport.week_start)).limit(limit)
    )
    reports = result.scalars().all()
    return [await _build_report_out(r, db) for r in reports]


@router.get("/latest", response_model=InStoreReportOut)
async def get_latest(
    generation: Optional[int] = Query(
        default=None,
        description="Filter trends to a single Set. Omit for the latest Set.",
    ),
    report_id: Optional[int] = Query(
        default=None,
        description="Which weekly report row the Set lives on. Omit for the newest. "
                    "Sets span many weeks now, so the UI passes the Set's own report_id.",
    ),
    db: AsyncSession = Depends(get_db),
):
    """A report + one of its Sets. Reports are still bucketed by week
    internally, but since 2026-09-28 the UI treats Sets as living in their
    (country, retailer, horizon) scope regardless of week — so callers
    address a Set by (report_id, generation) from /sets rather than
    assuming the newest report."""
    if report_id is not None:
        report = await db.get(InStoreTrendReport, report_id)
    else:
        report = (await db.execute(
            select(InStoreTrendReport).order_by(desc(InStoreTrendReport.week_start)).limit(1)
        )).scalar_one_or_none()
    if not report:
        raise HTTPException(status_code=404, detail="No reports yet")
    return await _build_report_out(report, db, generation=generation)


class InStoreSetOut(BaseModel):
    """One Set — for the Set tab bar. Identity is (report_id, generation):
    generation numbers restart each week, so on their own they collide
    across reports."""
    report_id: int
    generation: int
    run_at: datetime  # when this Set was run (min created_at of its trends)
    months_window: Optional[int] = None
    period_month: Optional[str] = None  # "YYYY-MM" the Set analysed; None = legacy multi-month
    country: Optional[str] = None
    retailer: Optional[str] = None  # None = all retailers in scope
    trend_count: int
    item_count: int  # sum of trend.item_count across the set


@router.get("/sets", response_model=list[InStoreSetOut])
async def list_sets(db: AsyncSession = Depends(get_db)):
    """EVERY Set across every report, oldest first. Powers the Set tab bar.

    History (2026-09-28): this used to return only the newest report's
    Sets. Reports are bucketed by ISO week in UTC, so the buyer's Monday-
    morning per-retailer runs (before 10:00 AEST = 00:00 UTC) landed on
    the previous week's report, and one afternoon run created a new
    report that hid all 18 of them. Weekly bucketing suits Product
    Trends (weekly re-scrapes) but not ad-hoc per-retailer store walks.
    The UI now filters this full list by scope, so a Set stays visible
    until deleted.

    A Set is homogeneous per (week, generation, window, country,
    retailer) — the engine stamps every trend in a run with the same
    tuple — so max() over those columns just hoists the shared value.
    """
    rows = await db.execute(
        select(
            InStoreTrendReport.id.label("report_id"),
            InStoreTrend.generation,
            func.min(InStoreTrend.created_at).label("run_at"),
            func.max(InStoreTrend.months_window).label("months_window"),
            func.max(InStoreTrend.period_month).label("period_month"),
            func.max(InStoreTrend.country).label("country"),
            func.max(InStoreTrend.retailer).label("retailer"),
            func.count(InStoreTrend.id).label("trend_count"),
            func.coalesce(func.sum(InStoreTrend.item_count), 0).label("item_count"),
        )
        .select_from(InStoreTrend)
        .join(InStoreTrendReport, InStoreTrendReport.week_start == InStoreTrend.week_start)
        .group_by(InStoreTrendReport.id, InStoreTrend.week_start, InStoreTrend.generation)
        .order_by(func.min(InStoreTrend.created_at))
    )
    return [
        InStoreSetOut(
            report_id=int(rid),
            generation=int(gen),
            run_at=run_at,
            months_window=(int(mw) if mw is not None else None),
            period_month=(str(pm) if pm else None),
            country=(str(ctry) if ctry else None),
            retailer=(str(rt) if rt else None),
            trend_count=int(tc),
            item_count=int(ic),
        )
        for rid, gen, run_at, mw, pm, ctry, rt, tc, ic in rows.all()
    ]


class ScopeRetailerOut(BaseModel):
    name: str
    item_count: int   # hero/main items with embeddings — what a run would load
    has_set: bool     # a Set already exists at this country + horizon + retailer


class ScopeCountsOut(BaseModel):
    """What's runnable at the current country + horizon. Powers the retailer
    dropdown: item counts so buyers know whether there's enough to analyse,
    and ✓ marks for scopes that already have a Set."""
    min_items: int
    total_items: int
    all_retailers_has_set: bool
    retailers: list[ScopeRetailerOut]


@router.get("/scope-counts", response_model=ScopeCountsOut)
async def scope_counts(
    country: Optional[str] = None,
    months_window: Optional[int] = Query(default=None, ge=0, le=60),
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    db: AsyncSession = Depends(get_db),
):
    # Same predicates as InStoreTrendEngine._load_items so the counts here
    # equal what the engine would actually cluster.
    from analysis.instore_trend_engine import _month_range
    from config import settings

    country = _validate_country(country)
    lo, hi = _month_range(months_window, month=month)

    base = (
        select(InStoreCatalogueImage.retailer, func.count(InStoreCatalogueItem.id))
        .select_from(InStoreCatalogueItem)
        .join(InStoreCatalogueImage, InStoreCatalogueItem.image_id == InStoreCatalogueImage.id)
        .where(InStoreCatalogueItem.embedding.isnot(None))
        .where(InStoreCatalogueItem.prominence.in_(["hero", "main"]))
    )
    if lo is not None:
        base = base.where(InStoreCatalogueImage.created_at >= lo)
    if hi is not None:
        base = base.where(InStoreCatalogueImage.created_at < hi)
    if country:
        base = base.where(InStoreCatalogueImage.country == country)
    rows = (await db.execute(
        base.group_by(InStoreCatalogueImage.retailer)
            .order_by(InStoreCatalogueImage.retailer)
    )).all()

    # Which scopes already have a Set — across EVERY week, matching /sets.
    # (Used to look only at the newest report, which would tick West Elm
    # alone while 18 older retailer Sets were live. 2026-09-28)
    q = select(InStoreTrend.retailer).distinct()
    if month:
        q = q.where(InStoreTrend.period_month == month)
    else:
        q = (q.where(InStoreTrend.months_window == months_window)
             if months_window is not None
             else q.where(InStoreTrend.months_window.is_(None)))
    q = (q.where(InStoreTrend.country == country)
         if country
         else q.where(InStoreTrend.country.is_(None)))
    have: set[Optional[str]] = {r for (r,) in (await db.execute(q)).all()}

    retailers = [
        ScopeRetailerOut(name=str(name), item_count=int(n), has_set=(str(name) in have))
        for name, n in rows if name
    ]
    return ScopeCountsOut(
        min_items=max(5, settings.trend_cluster_min_size) * 2,
        total_items=sum(int(n) for _, n in rows),
        all_retailers_has_set=(None in have),
        retailers=retailers,
    )


@router.post("/reselect-examples")
async def reselect_examples_route(
    report_id: Optional[int] = None,
    generation: Optional[int] = None,
    db: AsyncSession = Depends(get_db),
):
    """Re-pick example photos with the attribute-matched selection
    (2026-12-29). With report_id + generation: that Set, done now. Without:
    every Set, in the background. Each trend gets one vision check of its
    shortlisted crops (Sonnet, about 1–2 cents a trend; 2026-12-30)."""
    if report_id is None:
        from tasks.analysis_tasks import reselect_instore_examples_task
        task = reselect_instore_examples_task.apply_async(queue="reports")
        return {"status": "queued", "task_id": task.id}
    from analysis.instore_examples import reselect_examples
    report = await db.get(InStoreTrendReport, report_id)
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    trends = (await db.execute(select(InStoreTrend).where(
        InStoreTrend.week_start == report.week_start,
        InStoreTrend.generation == (generation or 1)))).scalars().all()
    if not trends:
        raise HTTPException(status_code=404, detail="That analysis has no trends")
    return {"status": "done", **(await reselect_examples(db, trends))}


class MonthCountOut(BaseModel):
    month: str          # "YYYY-MM"
    item_count: int     # analysable items (hero/main, embedded) shot that month
    has_set: bool       # a Set exists for this month at this country + retailer


@router.get("/month-counts", response_model=list[MonthCountOut])
async def month_counts(
    country: Optional[str] = None,
    retailer: Optional[str] = None,
    months: int = Query(default=12, ge=1, le=36),
    db: AsyncSession = Depends(get_db),
):
    """One row per calendar month, newest first, for the month buttons on
    In-store Trends (2026-12-01): the current month and the `months - 1`
    before it. Same item predicates as _load_items."""
    country = _validate_country(country)
    retailer = (retailer or "").strip() or None
    now = datetime.utcnow()
    keys: list[str] = []
    y, m = now.year, now.month
    for _ in range(months):
        keys.append(f"{y:04d}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    lo = datetime.strptime(keys[-1], "%Y-%m")

    yr = func.extract("year", InStoreCatalogueImage.created_at)
    mo = func.extract("month", InStoreCatalogueImage.created_at)
    q = (
        select(yr, mo, func.count(InStoreCatalogueItem.id))
        .select_from(InStoreCatalogueItem)
        .join(InStoreCatalogueImage, InStoreCatalogueItem.image_id == InStoreCatalogueImage.id)
        .where(InStoreCatalogueItem.embedding.isnot(None))
        .where(InStoreCatalogueItem.prominence.in_(["hero", "main"]))
        .where(InStoreCatalogueImage.created_at >= lo)
    )
    if country:
        q = q.where(InStoreCatalogueImage.country == country)
    if retailer:
        q = q.where(InStoreCatalogueImage.retailer == retailer)
    counts = {f"{int(a):04d}-{int(b):02d}": int(n) for a, b, n in (await db.execute(q.group_by(yr, mo))).all()}

    sq = select(InStoreTrend.period_month).distinct().where(InStoreTrend.period_month.in_(keys))
    sq = sq.where(InStoreTrend.country == country) if country else sq.where(InStoreTrend.country.is_(None))
    sq = sq.where(InStoreTrend.retailer == retailer) if retailer else sq.where(InStoreTrend.retailer.is_(None))
    have = {pm for (pm,) in (await db.execute(sq)).all()}
    return [MonthCountOut(month=k, item_count=counts.get(k, 0), has_set=k in have) for k in keys]


# :int converter so sibling static paths (/sets, /scope-counts, /latest)
# can never be swallowed by this param route — same trap /trends/compare hit.
@router.get("/{report_id:int}", response_model=InStoreReportOut)
async def get_report(report_id: int, db: AsyncSession = Depends(get_db)):
    report = await db.get(InStoreTrendReport, report_id)
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    return await _build_report_out(report, db)


def _validate_country(country: Optional[str]) -> Optional[str]:
    if country is None:
        return None
    up = country.upper()
    if up not in ("US", "AU"):
        raise HTTPException(status_code=400, detail="country must be 'US' or 'AU'")
    return up


@router.post("/generate")
async def generate_report(
    months_window: Optional[int] = Query(
        default=None, ge=0, le=60,
        description="Time horizon for shelf photos to analyse. 0 = current "
                    "month only. 1 = previous complete month only. N>=2 = "
                    "trailing N calendar months including current. Omit for "
                    "all time.",
    ),
    country: Optional[str] = Query(
        default=None,
        description="Restrict shelf photos to a single country ('US' or 'AU'). "
                    "Omit to analyse mixed across every country.",
    ),
    retailer: Optional[str] = Query(
        default=None,
        description="Restrict to a single retailer's shelf photos (exact match "
                    "on the catalogue's retailer tag). Omit for all retailers.",
    ),
    month: Optional[str] = Query(
        default=None, pattern=r"^\d{4}-\d{2}$",
        description="Analyse exactly this calendar month (YYYY-MM). Overrides months_window.",
    ),
):
    """Trigger a fresh in-store trend analysis."""
    from tasks.analysis_tasks import run_instore_trend_analysis_task
    country = _validate_country(country)
    retailer = (retailer or "").strip() or None
    task = run_instore_trend_analysis_task.apply_async(
        queue="reports", args=[None if month else months_window, country, retailer, month],
    )
    return {
        "task_id": task.id, "status": "queued",
        "months_window": None if month else months_window, "month": month,
        "country": country, "retailer": retailer,
    }


@router.post("/regenerate")
async def regenerate_report(
    months_window: Optional[int] = Query(
        default=None, ge=0, le=60,
        description="Time horizon for shelf photos to analyse. Same shape as /generate.",
    ),
    country: Optional[str] = Query(
        default=None,
        description="Restrict shelf photos to a single country ('US' or 'AU'). "
                    "Omit to analyse mixed across every country.",
    ),
    retailer: Optional[str] = Query(
        default=None,
        description="Restrict to a single retailer's shelf photos. Omit for all.",
    ),
    month: Optional[str] = Query(
        default=None, pattern=r"^\d{4}-\d{2}$",
        description="Analyse exactly this calendar month (YYYY-MM). Overrides months_window.",
    ),
):
    """Generate a new generation of trends for the current week (Try Again)."""
    from tasks.analysis_tasks import regenerate_instore_trend_analysis_task
    country = _validate_country(country)
    retailer = (retailer or "").strip() or None
    task = regenerate_instore_trend_analysis_task.apply_async(
        queue="reports", args=[None if month else months_window, country, retailer, month],
    )
    return {
        "task_id": task.id, "status": "queued",
        "months_window": None if month else months_window, "month": month,
        "country": country, "retailer": retailer,
    }


@router.delete("/clear")
async def clear_all(db: AsyncSession = Depends(get_db)):
    """Delete every in-store trend report, trend, example, and recommendation."""
    await db.execute(delete(InStoreTrendRecommendation))
    await db.execute(delete(InStoreTrendExample))
    await db.execute(delete(InStoreTrend))
    await db.execute(delete(InStoreTrendReport))
    await db.commit()
    return {"status": "cleared"}


@router.delete("/reports/{report_id}/generations/{generation}")
async def delete_set(
    report_id: int,
    generation: int,
    db: AsyncSession = Depends(get_db),
):
    """Hard-delete a single Set on an in-store trend report.

    Steps (order matters):
      1. Resolve the report's week_start.
      2. Count what's in this generation and what remains.
      3. Null any prev_trend_id backlinks pointing at the doomed rows.
      4. Delete recommendations, examples, then the trend rows.
      5. Prune the deleted IDs from report.trend_ids; recompute
         generation_count from what's left.

    Guardrails:
      - 404 if the report doesn't exist, or the generation has no trends.
      - 409 if deleting would leave the report with zero trends
        (clear the whole run via /clear instead).
    """
    from sqlalchemy import delete as sa_delete, update as sa_update

    report = await db.get(InStoreTrendReport, report_id)
    if not report:
        raise HTTPException(status_code=404, detail=f"Report {report_id} not found")

    count_row = await db.execute(
        select(func.count(InStoreTrend.id)).where(
            InStoreTrend.week_start == report.week_start,
            InStoreTrend.generation == generation,
        )
    )
    to_delete = count_row.scalar_one() or 0
    if to_delete == 0:
        raise HTTPException(
            status_code=404,
            detail=f"No in-store trends found for report {report_id} generation {generation}",
        )

    remaining_row = await db.execute(
        select(func.count(InStoreTrend.id)).where(
            InStoreTrend.week_start == report.week_start,
            InStoreTrend.generation != generation,
        )
    )
    remaining = remaining_row.scalar_one() or 0
    # Used to 409 here when this was the report's last Set. Now that Sets
    # live in their scope rather than "the newest report", one-Set reports
    # are normal (a lone West Elm run on a fresh week) and must be
    # deletable — the empty report row is removed below instead. (2026-09-28)
    last_set_on_report = remaining == 0

    id_rows = await db.execute(
        select(InStoreTrend.id).where(
            InStoreTrend.week_start == report.week_start,
            InStoreTrend.generation == generation,
        )
    )
    trend_ids = [tid for (tid,) in id_rows.all()]
    trend_id_set = set(trend_ids)

    # Null downstream backlinks (any trend elsewhere pointing at rows
    # we're about to delete). Momentum was never wired for In-store,
    # but the FK has no ON DELETE clause so we clear it defensively.
    unlinked_result = await db.execute(
        sa_update(InStoreTrend)
        .where(InStoreTrend.prev_trend_id.in_(trend_ids))
        .values(prev_trend_id=None)
    )
    unlinked = unlinked_result.rowcount or 0

    rec_result = await db.execute(
        sa_delete(InStoreTrendRecommendation).where(
            InStoreTrendRecommendation.trend_id.in_(trend_ids)
        )
    )
    recs_deleted = rec_result.rowcount or 0

    ex_result = await db.execute(
        sa_delete(InStoreTrendExample).where(
            InStoreTrendExample.trend_id.in_(trend_ids)
        )
    )
    examples_deleted = ex_result.rowcount or 0

    await db.execute(
        sa_delete(InStoreTrend).where(InStoreTrend.id.in_(trend_ids))
    )

    if last_set_on_report:
        # Nothing left on this week's report — drop the row so it can't be
        # picked as "newest" with zero trends.
        await db.delete(report)
        remaining_gens: list[int] = []
    else:
        report.trend_ids = [tid for tid in (report.trend_ids or []) if tid not in trend_id_set]
        gen_rows = await db.execute(
            select(InStoreTrend.generation)
            .where(InStoreTrend.week_start == report.week_start)
            .distinct()
        )
        remaining_gens = sorted({int(g) for (g,) in gen_rows.all()})
        report.generation_count = max(remaining_gens) if remaining_gens else 1

    await db.commit()

    return {
        "report_id": report_id,
        "generation": generation,
        "deleted_trends": to_delete,
        "deleted_examples": examples_deleted,
        "deleted_recommendations": recs_deleted,
        "unlinked_backlinks": unlinked,
        "remaining_generations": remaining_gens,
    }


@router.get("/task/{task_id}")
async def get_task_status(task_id: str):
    """Poll the status of a trend analysis Celery task."""
    from celery.result import AsyncResult
    from tasks.celery_app import app as celery_app

    result = AsyncResult(task_id, app=celery_app)
    state = result.state
    if state == "PROGRESS":
        info = result.info or {}
        return {"task_id": task_id, "state": "PROGRESS",
                "pct": info.get("pct", 0), "step": info.get("step", "")}
    elif state == "SUCCESS":
        return {"task_id": task_id, "state": "SUCCESS", "pct": 100, "step": "Complete!"}
    elif state == "FAILURE":
        return {"task_id": task_id, "state": "FAILURE", "pct": 0, "step": "Analysis failed"}
    else:
        return {"task_id": task_id, "state": state, "pct": 2, "step": "Queued…"}


class InStoreTrendRecommendationsPage(BaseModel):
    total: int
    items: list[InStoreTrendRecommendationOut]


@router.get(
    "/trend/{trend_id}/recommendations",
    response_model=InStoreTrendRecommendationsPage,
)
async def get_trend_recommendations(
    trend_id: int,
    limit: int = 48,
    offset: int = 0,
    only_best_sellers: bool = False,
    db: AsyncSession = Depends(get_db),
):
    """Paginated recommendations for an in-store trend.

    Powers the 'View all N recommended products' modal on the trend card.
    Reads the stored InStoreTrendRecommendation rows (matched by the
    engine via embedding similarity) rather than a live regex query —
    the recommendations are already carefully selected, and in-store's
    scale (dozens to hundreds per trend) doesn't need the live-catalogue
    approach we use for Online / Fragrance.

    Filters:
      - Image-quality gate (never surface a broken tile)
      - Optional best-sellers-only toggle
    Sort: best-sellers first, then original engine rank.
    """
    from sqlalchemy import func as sa_func
    from analysis.image_filter import image_ok_orm

    trend = await db.get(InStoreTrend, trend_id)
    if not trend:
        raise HTTPException(status_code=404, detail="In-store trend not found")

    base = (
        select(InStoreTrendRecommendation, Product, Retailer)
        .join(Product, InStoreTrendRecommendation.product_id == Product.id)
        .join(Retailer, Product.retailer_id == Retailer.id)
        .where(InStoreTrendRecommendation.trend_id == trend_id)
        .where(image_ok_orm())
    )
    if only_best_sellers:
        base = base.where(Product.is_best_seller == True)

    # Total count under the same filters
    total_row = await db.execute(
        select(sa_func.count()).select_from(base.subquery())
    )
    total = total_row.scalar_one() or 0

    page = (
        base.order_by(
            desc(Product.is_best_seller),
            InStoreTrendRecommendation.rank,
        )
        .limit(limit)
        .offset(offset)
    )
    rows = (await db.execute(page)).all()

    items = [
        InStoreTrendRecommendationOut(
            product_id=prod.id,
            name=prod.name,
            retailer_name=ret.name,
            retailer_slug=ret.slug,
            url=prod.url,
            price=prod.price,
            currency=prod.currency or "USD",
            primary_image_url=prod.primary_image_url,
            similarity=rec.similarity,
            is_best_seller=bool(prod.is_best_seller),
        )
        for rec, prod, ret in rows
    ]
    return InStoreTrendRecommendationsPage(total=total, items=items)


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _build_report_out(
    report: InStoreTrendReport,
    db: AsyncSession,
    generation: Optional[int] = None,
) -> InStoreReportOut:
    if not report.trend_ids:
        return InStoreReportOut(
            id=report.id, week_start=report.week_start, title=report.title,
            summary=report.summary, total_items_analysed=report.total_items_analysed,
            trend_count=0, months_window=report.months_window, country=None, retailer=None,
            set_run_at=None,
            rising_trends=[], new_trends=[], declining_trends=[],
            all_trends=[], created_at=report.created_at,
        )

    # Resolve which Set to show. Default = latest generation for this
    # report (so the buyer lands on their newest Set on first load,
    # matching Product Trends' behaviour).
    if generation is None:
        latest_gen_row = await db.execute(
            select(func.max(InStoreTrend.generation))
            .where(InStoreTrend.week_start == report.week_start)
        )
        generation = latest_gen_row.scalar_one_or_none() or 1

    q = (
        select(InStoreTrend)
        .where(InStoreTrend.id.in_(report.trend_ids))
        .where(InStoreTrend.generation == generation)
        .order_by(desc(InStoreTrend.item_count))
    )
    result = await db.execute(q)
    trends = result.scalars().all()
    trend_ids = [t.id for t in trends]

    # Header horizon + country = whatever the Set actually being shown
    # was stamped with. Legacy trends (pre per-trend columns) fall back
    # to the report row's months_window; country falls back to None
    # (was mixed before the column existed).
    active_window = report.months_window
    active_period: Optional[str] = trends[0].period_month if trends else None
    active_country: Optional[str] = None
    active_retailer: Optional[str] = None
    if trends:
        window_from_trends = trends[0].months_window
        if window_from_trends is not None:
            active_window = window_from_trends
        active_country = trends[0].country
        active_retailer = trends[0].retailer
    set_run_at = min((t.created_at for t in trends if t.created_at), default=None)

    # Bulk-fetch examples + their items + parent images for retailer/image_id.
    # "Is-a-product" gate — filter to items that Claude Vision actually
    # classified as physical products, not signage / section headers /
    # background shelf edges:
    #   - cropped_file_path IS NOT NULL: Claude successfully cropped a region
    #   - prominence != 'background': item was foreground on the shelf
    #   - has at least one classification tag: colours OR materials OR patterns
    #     OR style_tags is non-empty (Claude classified it as a real product)
    from sqlalchemy import or_ as sa_or
    ex_result = await db.execute(
        select(InStoreTrendExample, InStoreCatalogueItem, InStoreCatalogueImage)
        .join(InStoreCatalogueItem, InStoreTrendExample.item_id == InStoreCatalogueItem.id)
        .join(InStoreCatalogueImage, InStoreCatalogueItem.image_id == InStoreCatalogueImage.id)
        .where(InStoreTrendExample.trend_id.in_(trend_ids))
        .where(InStoreCatalogueItem.cropped_file_path.isnot(None))
        .where(sa_or(
            InStoreCatalogueItem.prominence.is_(None),
            InStoreCatalogueItem.prominence != "background",
        ))
        # At least one classification tag populated — Claude Vision only
        # writes these when it identified a real product. Signage /
        # section headers / blank crops leave them null.
        .where(sa_or(
            InStoreCatalogueItem.colours.isnot(None),
            InStoreCatalogueItem.materials.isnot(None),
            InStoreCatalogueItem.patterns.isnot(None),
            InStoreCatalogueItem.style_tags.isnot(None),
        ))
        .order_by(desc(InStoreTrendExample.relevance_score))
    )
    examples_by_trend: dict[int, list[InStoreTrendExampleItemOut]] = {}
    for ex, item, image in ex_result.all():
        examples_by_trend.setdefault(ex.trend_id, []).append(
            InStoreTrendExampleItemOut(
                id=item.id,
                product_name=item.product_name,
                category=item.category,
                subcategory=item.subcategory,
                product_segment=item.product_segment,
                image_id=item.image_id,
                has_crop=bool(item.cropped_file_path),
                retailer=image.retailer,
            )
        )

    # Bulk-fetch recommendations + their products + retailer name.
    # Image gate — never surface a broken tile. Best-sellers first, then
    # the engine's original rank (embedding similarity ordering).
    from analysis.image_filter import image_ok_orm
    rec_result = await db.execute(
        select(InStoreTrendRecommendation, Product, Retailer)
        .join(Product, InStoreTrendRecommendation.product_id == Product.id)
        .join(Retailer, Product.retailer_id == Retailer.id)
        .where(InStoreTrendRecommendation.trend_id.in_(trend_ids))
        .where(image_ok_orm())
        .order_by(
            InStoreTrendRecommendation.trend_id,
            desc(Product.is_best_seller),
            InStoreTrendRecommendation.rank,
        )
    )
    recs_by_trend: dict[int, list[InStoreTrendRecommendationOut]] = {}
    for rec, prod, ret in rec_result.all():
        recs_by_trend.setdefault(rec.trend_id, []).append(
            InStoreTrendRecommendationOut(
                product_id=prod.id,
                name=prod.name,
                retailer_name=ret.name,
                retailer_slug=ret.slug,
                url=prod.url,
                price=prod.price,
                currency=prod.currency or "USD",
                primary_image_url=prod.primary_image_url,
                similarity=rec.similarity,
                is_best_seller=bool(prod.is_best_seller),
            )
        )

    def to_out(t: InStoreTrend) -> InStoreTrendOut:
        recs = recs_by_trend.get(t.id, [])
        return InStoreTrendOut(
            id=t.id, name=t.name, description=t.description, rationale=t.rationale,
            category=t.category, status=t.status.value, momentum=t.momentum,
            item_count=t.item_count, momentum_pct=t.momentum_pct,
            dominant_colours=t.dominant_colours or [],
            dominant_materials=t.dominant_materials or [],
            dominant_patterns=t.dominant_patterns or [],
            dominant_styles=t.dominant_styles or [],
            dominant_taxonomy=t.dominant_taxonomy or [],
            examples=examples_by_trend.get(t.id, []),
            # Trim the recommendations list embedded in the report — the
            # card only needs the first ~6 for hero images. The rest are
            # fetched paginated via /trend/{id}/recommendations when the
            # user opens the "View all N" modal.
            recommendations=recs[:6],
            total_recommendation_count=len(recs),
            evidence_count=(len(t.evidence_item_ids) if t.evidence_item_ids is not None else None),
            example_check=t.example_check,
        )

    rising = [to_out(t) for t in trends if t.status == TrendStatus.RISING]
    new = [to_out(t) for t in trends if t.status == TrendStatus.NEW]
    declining = [to_out(t) for t in trends if t.status == TrendStatus.DECLINING]

    return InStoreReportOut(
        id=report.id, week_start=report.week_start, title=report.title,
        summary=report.summary, total_items_analysed=report.total_items_analysed,
        trend_count=len(trends), months_window=active_window, period_month=active_period, country=active_country,
        retailer=active_retailer, set_run_at=set_run_at,
        rising_trends=rising, new_trends=new, declining_trends=declining,
        all_trends=[to_out(t) for t in trends],
        created_at=report.created_at,
    )
