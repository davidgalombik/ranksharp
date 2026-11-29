"""FastAPI application entry point."""
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from database.db import init_db, seed_retailers, seed_aldi_recommender
from api.routes import trends, products, retailers, reports, scrape_jobs, aldi, aldi_recommend, instore, instore_catalogue, instore_trends, fragrance_trends, csv_upload, admin, ranksharp, costs, instore_whitespace
from config import settings
import structlog

# Silence HTTPX's per-request INFO logs (one line per Anthropic/etc call)
logging.getLogger("httpx").setLevel(logging.WARNING)

log = structlog.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("startup_begin")
    await init_db()
    await seed_retailers()
    await seed_aldi_recommender()
    # Fill in images for ALDI recommendation cards saved without one
    # (2026-11-18). Idempotent; a queue outage must never block startup.
    try:
        from tasks.aldi_recommend_tasks import backfill_aldi_thumbnails
        backfill_aldi_thumbnails.delay()
    except Exception as exc:  # noqa: BLE001
        log.warning("aldi_thumbnail_backfill_not_queued", error=str(exc))
    log.info("startup_complete")
    yield
    log.info("shutdown")


app = FastAPI(
    title="Retail Trend Tracker",
    description="Analyses home décor & storage products across 40+ retailers to identify trends.",
    version="1.0.0",
    lifespan=lifespan,
)

_origins = [o.strip() for o in settings.allowed_origins.split(",")]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(trends.router, prefix="/api/trends", tags=["Trends"])
app.include_router(products.router, prefix="/api/products", tags=["Products"])
app.include_router(retailers.router, prefix="/api/retailers", tags=["Retailers"])
app.include_router(csv_upload.router, prefix="/api/retailers/csv-upload", tags=["CSV Upload"])
app.include_router(reports.router, prefix="/api/reports", tags=["Reports"])
app.include_router(scrape_jobs.router, prefix="/api/scrape-jobs", tags=["Scrape Jobs"])
app.include_router(aldi.router, prefix="/api/aldi", tags=["Aldi"])
app.include_router(aldi_recommend.router, prefix="/api/aldi", tags=["Aldi Recommendations"])
app.include_router(instore.router, prefix="/api/instore", tags=["In-store"])
app.include_router(instore_catalogue.router, prefix="/api/instore-catalogue", tags=["In-store Catalogue"])
app.include_router(instore_trends.router, prefix="/api/instore-trends", tags=["In-store Trends"])
app.include_router(fragrance_trends.router, prefix="/api/fragrance-trends", tags=["Fragrance Trends"])
app.include_router(admin.router, prefix="/api/admin", tags=["Admin"])
app.include_router(ranksharp.router, prefix="/api/ranksharp", tags=["Ranksharp Catalogue"])
app.include_router(costs.router, prefix="/api/costs", tags=["Costs"])
app.include_router(instore_whitespace.router, prefix="/api/instore-whitespace", tags=["In-store White Space"])


@app.get("/health")
async def health():
    return {"status": "ok"}
