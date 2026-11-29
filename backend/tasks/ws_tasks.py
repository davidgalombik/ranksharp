"""Worker tasks for In-store White Space, steps 1 and 2 (2026-11-29).

Routed to the "reports" queue (celery_app.task_routes), like ALDI Trends
runs, so a catalogue backlog on "aldi" never holds them up.
"""
from __future__ import annotations

import asyncio
from datetime import datetime

import structlog
from sqlalchemy import select as sa_select, func

from analysis import whitespace as ws
from database.models import InStoreTrend, InStoreTrendReport, WsRangeItem, WsRangeUpload, WsReport
from tasks.aldi_tasks import _get_session
from tasks.celery_app import app

log = structlog.get_logger()


def month_label(month: str) -> str:
    try:
        return datetime.strptime(month, "%Y-%m").strftime("%B %Y")
    except ValueError:
        return month


@app.task(bind=True, max_retries=0)
def extract_ws_range(self, report_id: int, upload_ids: list[int]) -> dict:
    """Read the products off each new range image and append them to the table."""
    db = _get_session()
    try:
        report = db.get(WsReport, report_id)
        if not report:
            return {"status": "not_found"}
        position = int(db.execute(sa_select(func.coalesce(func.max(WsRangeItem.position), 0))
                                  .where(WsRangeItem.report_id == report_id)).scalar_one())
        added, failed = 0, 0
        for uid in upload_ids:
            up = db.get(WsRangeUpload, uid)
            if not up or up.report_id != report_id:
                continue
            try:
                products = asyncio.run(ws.extract_range(up.image, report.category, ref_id=report_id))
            except Exception as exc:  # noqa: BLE001
                log.error("ws_extract_failed", report_id=report_id, upload_id=uid, error=str(exc))
                up.status, up.error = "failed", str(exc)[:500]
                failed += 1
                db.commit()
                continue
            for p in products:
                position += 1
                db.add(WsRangeItem(report_id=report_id, position=position, upload_id=uid, bbox=p.get("bbox"),
                                   name=p["name"], type=p["type"], material=p["material"], colour=p["colour"],
                                   pattern=p["pattern"], theme=p["theme"]))
            up.status, up.error = "done", None
            added += len(products)
            db.commit()
        pending = db.execute(sa_select(func.count(WsRangeUpload.id)).where(
            WsRangeUpload.report_id == report_id, WsRangeUpload.status == "pending")).scalar_one()
        if not pending:
            any_items = db.execute(sa_select(func.count(WsRangeItem.id)).where(
                WsRangeItem.report_id == report_id)).scalar_one()
            report.range_status = "ready" if any_items or not failed else "failed"
            report.range_error = (f"{failed} image(s) could not be read. Add the products by hand or try another image."
                                  if failed else None)
            report.updated_at = datetime.utcnow()
            db.commit()
        log.info("ws_range_extracted", report_id=report_id, added=added, failed=failed)
        return {"status": "done", "added": added, "failed": failed}
    finally:
        db.close()


@app.task(bind=True, max_retries=0)
def coverage_ws(self, report_id: int, analysis_report_id: int, analysis_generation: int) -> dict:
    """Check every in-store theme of the chosen Set against the category's range."""
    db = _get_session()
    try:
        report = db.get(WsReport, report_id)
        if not report:
            return {"status": "not_found"}
        if report.coverage_status not in ("queued", "running"):
            return {"status": "skipped", "current": report.coverage_status}
        report.coverage_status, report.coverage_error = "running", None
        db.commit()
        try:
            tr = db.get(InStoreTrendReport, analysis_report_id)
            if not tr:
                raise RuntimeError("The in-store analysis chosen for this month no longer exists.")
            trends = db.execute(sa_select(InStoreTrend).where(
                InStoreTrend.week_start == tr.week_start, InStoreTrend.generation == analysis_generation)
                .order_by(InStoreTrend.item_count.desc())).scalars().all()
            if not trends:
                raise RuntimeError("The chosen in-store analysis has no trends.")
            items = db.execute(sa_select(WsRangeItem).where(WsRangeItem.report_id == report_id)
                               .order_by(WsRangeItem.position)).scalars().all()
            rows = asyncio.run(ws.coverage_check(
                report.category, month_label(report.month),
                [{"name": i.name, "type": i.type, "material": i.material, "colour": i.colour,
                  "pattern": i.pattern, "theme": i.theme} for i in items],
                [{"id": t.id, "name": t.name, "category": t.category, "description": t.description,
                  "momentum": t.momentum, "item_count": t.item_count,
                  "dominant_colours": t.dominant_colours, "dominant_materials": t.dominant_materials,
                  "dominant_patterns": t.dominant_patterns, "dominant_styles": t.dominant_styles} for t in trends],
                ref_id=report_id,
            ))
            report = db.get(WsReport, report_id)
            if report.coverage_status == "running":   # not re-queued or reset meanwhile
                report.coverage = rows
                report.coverage_status = "ready"
                report.gaps_approved_at = None
                report.updated_at = datetime.utcnow()
                db.commit()
            log.info("ws_coverage_done", report_id=report_id, themes=len(rows))
            return {"status": "done", "themes": len(rows)}
        except Exception as exc:  # noqa: BLE001
            log.error("ws_coverage_failed", report_id=report_id, error=str(exc))
            db.rollback()
            report = db.get(WsReport, report_id)
            report.coverage_status, report.coverage_error = "failed", str(exc)[:500]
            db.commit()
            return {"status": "failed"}
    finally:
        db.close()
