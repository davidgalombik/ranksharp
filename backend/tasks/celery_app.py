"""Celery application with beat schedule for weekly scraping."""
import logging
from celery import Celery
from celery.schedules import crontab
from config import settings

# Silence HTTPX's per-request INFO logs (one line per Anthropic/etc call)
logging.getLogger("httpx").setLevel(logging.WARNING)

app = Celery("trend_tracker")

app.conf.update(
    broker_url=settings.celery_broker_url,
    result_backend=settings.celery_result_backend,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_routes={
        # Interactive ALDI Trends work (2026-11-18): report uploads and
        # recommendation runs go to the otherwise idle "reports" queue so a
        # buyer's click is not stuck behind a catalogue backlog on "aldi"
        # (a 1,400-photo upload once took most of a day to drain). Every
        # worker already consumes "reports", so no start-command change is
        # needed, and a worker cycles across its queues, so these start at
        # the next free slot. Exact names win over the globs below.
        "tasks.aldi_tasks.analyse_aldi_upload": {"queue": "reports"},
        "tasks.aldi_recommend_tasks.recommend_aldi_products": {"queue": "reports"},
        "tasks.aldi_recommend_tasks.backfill_aldi_thumbnails": {"queue": "reports"},
        # In-store White Space (2026-11-29): range extraction and coverage
        # checks are interactive, so they skip the catalogue backlog too.
        "tasks.ws_tasks.*": {"queue": "reports"},
        "tasks.scrape_tasks.*": {"queue": "scrape"},
        "tasks.analysis_tasks.*": {"queue": "analysis"},
        "tasks.aldi_tasks.*": {"queue": "aldi"},
        "tasks.aldi_recommend_tasks.*": {"queue": "aldi"},
        "tasks.instore_tasks.*": {"queue": "aldi"},
        "tasks.catalogue_tasks.*": {"queue": "aldi"},
        "tasks.report_tasks.*": {"queue": "reports"},
    },
    beat_schedule={
        # Every 10 minutes — reset any products stuck in RUNNING and re-queue them
        "reset-stuck-analyses": {
            "task": "tasks.analysis_tasks.reset_stuck_analyses",
            "schedule": crontab(minute="*/10"),
        },
        # Every 10 min, offset from the above — re-queue catalogue images
        # whose analysis task was lost (pending >15 min / analysing >45 min).
        # Self-heal for the 25-Sep failure mode. (2026-09-28)
        "requeue-stuck-catalogue-images": {
            "task": "tasks.catalogue_tasks.requeue_stuck_catalogue_images",
            "schedule": crontab(minute="5-59/10"),
        },
        # Hourly — auto-finalise sessions abandoned in UPLOADING for >24h
        "finalise-stale-instore-sessions": {
            "task": "tasks.instore_tasks.finalise_stale_instore_sessions",
            "schedule": crontab(minute=17),  # off :00 to stagger
        },
        "finalise-stale-aldi-sessions": {
            "task": "tasks.aldi_tasks.finalise_stale_aldi_sessions",
            "schedule": crontab(minute=23),
        },
        # Phase 5 (2026-11-04): daily backstop that distils any new ALDI
        # recommendation feedback into each team's learned rules, and a
        # weekly re-check of pick links (Monday 03:05 UTC).
        "distill-aldi-feedback": {
            "task": "tasks.aldi_recommend_tasks.distill_all_teams",
            "schedule": crontab(minute=10, hour=2),
        },
        "recheck-aldi-links": {
            "task": "tasks.aldi_recommend_tasks.recheck_aldi_links",
            "schedule": crontab(minute=5, hour=3, day_of_week=1),
        },
    },
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    # Celery stores the return value of every task in Redis by default, forever.
    # That fills the Redis volume and causes MISCONF errors when snapshot writes
    # fail. Expire results after 1 hour — we never read them after the fact.
    result_expires=3600,
    # Also don't keep sent-event state for the default queue.
    task_ignore_result=False,
)

# Explicitly include task modules so Celery registers them on startup
app.conf.update(include=["tasks.scrape_tasks", "tasks.analysis_tasks", "tasks.aldi_tasks", "tasks.aldi_recommend_tasks", "tasks.instore_tasks", "tasks.catalogue_tasks", "tasks.ws_tasks"])
