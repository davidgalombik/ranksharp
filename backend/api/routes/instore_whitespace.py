"""In-store White Space API, steps 1 and 2 (2026-11-29).

Month → three category reports. Step 1: upload the ALDI range and check the
extracted table. Step 2: coverage check of the month's in-store themes,
edited and approved by the team. See analysis/whitespace.py.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select, delete as sa_delete
from sqlalchemy.ext.asyncio import AsyncSession

from analysis.whitespace import CATEGORIES, GAP_KINDS, RESULTS, file_to_pages
from api.routes.instore_trends import list_sets
from database.db import get_db
from database.models import WsMonth, WsRangeItem, WsRangeUpload, WsReport

router = APIRouter()

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
ALLOWED_EXT = {"png", "jpg", "jpeg", "webp", "heic", "heif", "pdf"}


def _month_ok(month: str) -> str:
    try:
        datetime.strptime(month, "%Y-%m")
    except ValueError:
        raise HTTPException(status_code=400, detail="month must be YYYY-MM")
    return month


def _window_label(mw: Optional[int], run_at: Optional[datetime]) -> str:
    if mw is None:
        return "All time"
    if mw == 0 and run_at:
        return run_at.strftime("%b %Y")
    if mw == 1:
        return "Last month"
    return f"Last {mw} months"


def _set_out(s, is_default: bool) -> dict:
    return {
        "report_id": s.report_id, "generation": s.generation,
        "run_at": s.run_at.isoformat() if s.run_at else None,
        "country": s.country, "retailer": s.retailer, "months_window": s.months_window,
        "trend_count": s.trend_count, "item_count": s.item_count, "is_default": is_default,
        "label": " · ".join([
            s.country or "All countries", s.retailer or "All retailers", _window_label(s.months_window, s.run_at),
            f"run {s.run_at.strftime('%-d %b') if s.run_at else '?'}", f"{s.trend_count} trends",
        ]),
    }


async def _resolve_analysis(db: AsyncSession, month: str) -> Optional[dict]:
    """The Set this month compares against: the one chosen, else US · all
    retailers · run in that month · latest Set (falling back to the latest
    such Set before the month ends, then the latest US Set)."""
    sets = await list_sets(db)
    row = await db.get(WsMonth, month)
    if row and row.analysis_report_id is not None:
        for s in sets:
            if s.report_id == row.analysis_report_id and s.generation == row.analysis_generation:
                return _set_out(s, False)
    start = datetime.strptime(month, "%Y-%m")
    end = datetime(start.year + (start.month == 12), start.month % 12 + 1, 1)
    us_all = [s for s in sets if s.country == "US" and not s.retailer and s.run_at]
    for pool in ([s for s in us_all if start <= s.run_at < end], [s for s in us_all if s.run_at < end], us_all):
        if pool:
            return _set_out(max(pool, key=lambda s: s.run_at), True)
    return None


async def _get_reports(db: AsyncSession, month: str) -> list[WsReport]:
    rows = (await db.execute(select(WsReport).where(WsReport.month == month))).scalars().all()
    have = {r.category for r in rows}
    for cat in CATEGORIES:
        if cat not in have:
            db.add(WsReport(month=month, category=cat))
    if len(have) < len(CATEGORIES):
        await db.commit()
        rows = (await db.execute(select(WsReport).where(WsReport.month == month))).scalars().all()
    order = list(CATEGORIES)
    return sorted(rows, key=lambda r: order.index(r.category) if r.category in order else 99)


def _counts(coverage: list) -> dict:
    out = {"covered": 0, "thin": 0, "gap": 0, "no_fit": 0, "on": 0}
    for r in coverage or []:
        out[r.get("result", "gap")] = out.get(r.get("result", "gap"), 0) + 1
        out["on"] += 1 if r.get("on") else 0
    return out


async def _summary(db: AsyncSession, r: WsReport) -> dict:
    items = (await db.execute(select(WsRangeItem.id).where(WsRangeItem.report_id == r.id))).scalars().all()
    return {
        "id": r.id, "month": r.month, "category": r.category, "label": CATEGORIES[r.category]["label"],
        "range_status": r.range_status, "range_error": r.range_error, "item_count": len(items),
        "range_checked_at": r.range_checked_at.isoformat() if r.range_checked_at else None,
        "coverage_status": r.coverage_status, "coverage_error": r.coverage_error,
        "coverage_counts": _counts(r.coverage),
        "gaps_approved_at": r.gaps_approved_at.isoformat() if r.gaps_approved_at else None,
    }


async def _detail(db: AsyncSession, r: WsReport) -> dict:
    uploads = (await db.execute(select(WsRangeUpload.id, WsRangeUpload.filename, WsRangeUpload.display_name,
                                       WsRangeUpload.page, WsRangeUpload.status, WsRangeUpload.error,
                                       WsRangeUpload.created_at)
                                .where(WsRangeUpload.report_id == r.id).order_by(WsRangeUpload.id))).all()
    items = (await db.execute(select(WsRangeItem).where(WsRangeItem.report_id == r.id)
                              .order_by(WsRangeItem.position, WsRangeItem.id))).scalars().all()
    out = await _summary(db, r)
    out.update({
        "uploads": [{"id": u.id, "filename": u.filename, "display_name": u.display_name or u.filename,
                     "page": u.page, "status": u.status, "error": u.error,
                     "image_url": f"/api/instore-whitespace/uploads/{u.id}/image"} for u in uploads],
        "items": [{"id": i.id, "upload_id": i.upload_id, "bbox": i.bbox, "name": i.name, "type": i.type,
                   "material": i.material, "colour": i.colour, "pattern": i.pattern, "theme": i.theme} for i in items],
        "coverage": r.coverage or [],
        "coverage_analysis": r.coverage_analysis,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        "analysis": await _resolve_analysis(db, r.month),
    })
    return out


async def _report(db: AsyncSession, report_id: int) -> WsReport:
    r = await db.get(WsReport, report_id)
    if not r:
        raise HTTPException(status_code=404, detail="Report not found")
    return r


# ── Month ────────────────────────────────────────────────────────────────────

@router.get("/months/{month}")
async def get_month(month: str, db: AsyncSession = Depends(get_db)):
    _month_ok(month)
    reports = await _get_reports(db, month)
    return {"month": month, "analysis": await _resolve_analysis(db, month),
            "reports": [await _summary(db, r) for r in reports]}


class AnalysisBody(BaseModel):
    report_id: Optional[int] = None      # both null = back to the default
    generation: Optional[int] = None


@router.put("/months/{month}/analysis")
async def set_month_analysis(month: str, body: AnalysisBody, db: AsyncSession = Depends(get_db)):
    _month_ok(month)
    row = await db.get(WsMonth, month)
    if not row:
        row = WsMonth(month=month)
        db.add(row)
    row.analysis_report_id = body.report_id
    row.analysis_generation = body.generation if body.report_id is not None else None
    row.updated_at = datetime.utcnow()
    await db.commit()
    return {"month": month, "analysis": await _resolve_analysis(db, month)}


@router.get("/analyses")
async def list_analyses(db: AsyncSession = Depends(get_db)):
    """Every in-store analysis Set, newest first, for "Change analysis"."""
    sets = await list_sets(db)
    return [_set_out(s, False) for s in sorted(sets, key=lambda s: s.run_at or datetime.min, reverse=True)]


# ── Report ───────────────────────────────────────────────────────────────────

@router.get("/reports/{report_id}")
async def get_report(report_id: int, db: AsyncSession = Depends(get_db)):
    return await _detail(db, await _report(db, report_id))


@router.post("/reports/{report_id}/uploads", status_code=202)
async def upload_range(report_id: int, files: list[UploadFile] = File(...), replace: bool = Form(False),
                       db: AsyncSession = Depends(get_db)):
    """Add range images (or replace them all). PDFs become one page each.
    Products are read off each page in the worker and appended to the table."""
    r = await _report(db, report_id)
    if r.range_status == "extracting":
        raise HTTPException(status_code=409, detail="Still reading the last upload. Try again in a moment.")
    pages: list[tuple[str, int, bytes]] = []
    for f in files:
        name = (f.filename or "upload").strip()[:300]
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext not in ALLOWED_EXT:
            raise HTTPException(status_code=400, detail=f"{name}: use PNG, JPEG, WebP, HEIC or PDF")
        data = await f.read()
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=400, detail=f"{name}: larger than 20 MB")
        try:
            jpegs = await run_in_threadpool(file_to_pages, data, name)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"{name}: could not open the file ({exc})")
        pages += [(name, i + 1, j) for i, j in enumerate(jpegs)]
    if not pages:
        raise HTTPException(status_code=400, detail="No images in the upload")
    if replace:
        await db.execute(sa_delete(WsRangeItem).where(WsRangeItem.report_id == report_id))
        await db.execute(sa_delete(WsRangeUpload).where(WsRangeUpload.report_id == report_id))
        r.range_checked_at = None
    new = []
    for name, page, jpg in pages:
        up = WsRangeUpload(report_id=report_id, filename=name, page=page, image=jpg, status="pending",
                           display_name=(f"{name} · page {page}" if page > 1 else name))
        db.add(up)
        new.append(up)
    r.range_status, r.range_error = "extracting", None
    r.updated_at = datetime.utcnow()
    await db.commit()
    from tasks.ws_tasks import extract_ws_range
    try:
        extract_ws_range.delay(report_id, [u.id for u in new])
    except Exception as exc:  # noqa: BLE001
        r.range_status, r.range_error = "failed", f"Could not queue the upload: {exc}"
        await db.commit()
        raise HTTPException(status_code=503, detail="Worker queue unavailable — try again in a minute")
    return await _detail(db, r)


@router.get("/uploads/{upload_id}/image")
async def upload_image(upload_id: int, db: AsyncSession = Depends(get_db)):
    up = await db.get(WsRangeUpload, upload_id)
    if not up:
        raise HTTPException(status_code=404, detail="Image not found")
    return Response(content=bytes(up.image), media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


class UploadPatch(BaseModel):
    display_name: str


@router.patch("/uploads/{upload_id}")
async def rename_upload(upload_id: int, body: UploadPatch, db: AsyncSession = Depends(get_db)):
    up = await db.get(WsRangeUpload, upload_id)
    if not up:
        raise HTTPException(status_code=404, detail="Image not found")
    up.display_name = (body.display_name or "").strip()[:300] or up.filename
    await db.commit()
    return {"id": up.id, "display_name": up.display_name}


@router.delete("/uploads/{upload_id}")
async def delete_upload(upload_id: int, db: AsyncSession = Depends(get_db)):
    """Remove one image and the products read from it."""
    up = await db.get(WsRangeUpload, upload_id)
    if not up:
        raise HTTPException(status_code=404, detail="Image not found")
    r = await _report(db, up.report_id)
    await db.execute(sa_delete(WsRangeItem).where(WsRangeItem.upload_id == upload_id))
    await db.execute(sa_delete(WsRangeUpload).where(WsRangeUpload.id == upload_id))
    r.updated_at = datetime.utcnow()
    left = (await db.execute(select(WsRangeUpload.id).where(WsRangeUpload.report_id == r.id))).scalars().all()
    if not left:
        items = (await db.execute(select(WsRangeItem.id).where(WsRangeItem.report_id == r.id))).scalars().all()
        if not items:
            r.range_status, r.range_checked_at = "empty", None
    await db.commit()
    return await _detail(db, r)


class ItemBody(BaseModel):
    id: Optional[int] = None
    upload_id: Optional[int] = None
    bbox: Optional[list[float]] = None
    name: str = ""
    type: str = ""
    material: str = ""
    colour: str = ""
    pattern: str = ""
    theme: str = ""


@router.put("/reports/{report_id}/items")
async def save_items(report_id: int, body: list[ItemBody], db: AsyncSession = Depends(get_db)):
    """Save the whole range table as the team left it: rows updated by id,
    new rows added, missing rows removed. Order = list order."""
    r = await _report(db, report_id)
    existing = {i.id: i for i in (await db.execute(select(WsRangeItem).where(WsRangeItem.report_id == report_id))).scalars().all()}
    keep = set()
    for pos, b in enumerate(body, 1):
        vals = {k: (getattr(b, k) or "").strip()[:200 if k == "name" else 120]
                for k in ("name", "type", "material", "colour", "pattern", "theme")}
        it = existing.get(b.id) if b.id is not None else None
        if it:
            for k, v in vals.items():
                setattr(it, k, v)
            it.position = pos
            keep.add(it.id)
        else:
            db.add(WsRangeItem(report_id=report_id, position=pos, upload_id=None, bbox=None, **vals))
    for iid, it in existing.items():
        if iid not in keep:
            await db.delete(it)
    r.updated_at = datetime.utcnow()
    if r.range_checked_at is not None:
        r.range_checked_at = datetime.utcnow()   # the checked range changed; step 2 offers a re-check
    if r.range_status in ("empty", "failed") and body:
        r.range_status, r.range_error = "ready", None
    await db.commit()
    return await _detail(db, r)


async def _start_coverage(db: AsyncSession, r: WsReport) -> None:
    analysis = await _resolve_analysis(db, r.month)
    if not analysis:
        raise HTTPException(status_code=409, detail="There is no in-store analysis to compare against yet. "
                                                    "Run one on the In-store trends tab first.")
    items = (await db.execute(select(WsRangeItem.id).where(WsRangeItem.report_id == r.id))).scalars().all()
    if not items:
        raise HTTPException(status_code=409, detail="Add the ALDI range first.")
    r.coverage_status, r.coverage_error = "queued", None
    r.coverage_analysis = {**analysis, "checked_at": datetime.utcnow().isoformat()}
    await db.commit()
    from tasks.ws_tasks import coverage_ws
    try:
        coverage_ws.delay(r.id, analysis["report_id"], analysis["generation"])
    except Exception as exc:  # noqa: BLE001
        r.coverage_status, r.coverage_error = "failed", f"Could not queue the check: {exc}"
        await db.commit()
        raise HTTPException(status_code=503, detail="Worker queue unavailable — try again in a minute")


@router.post("/reports/{report_id}/range/confirm", status_code=202)
async def confirm_range(report_id: int, db: AsyncSession = Depends(get_db)):
    """The team has checked the table: mark it and run the coverage check."""
    r = await _report(db, report_id)
    if r.range_status == "extracting":
        raise HTTPException(status_code=409, detail="Still reading the upload.")
    r.range_checked_at = datetime.utcnow()
    await _start_coverage(db, r)
    return await _detail(db, r)


@router.post("/reports/{report_id}/coverage/run", status_code=202)
async def rerun_coverage(report_id: int, db: AsyncSession = Depends(get_db)):
    r = await _report(db, report_id)
    if r.coverage_status in ("queued", "running"):
        raise HTTPException(status_code=409, detail="The check is already running.")
    await _start_coverage(db, r)
    return await _detail(db, r)


class CoverageRow(BaseModel):
    trend_id: int
    result: str
    gap_kind: str = ""
    search_ideas: list[str] = []
    on: bool = False


@router.put("/reports/{report_id}/coverage")
async def save_coverage(report_id: int, body: list[CoverageRow], db: AsyncSession = Depends(get_db)):
    """The team's edits to the check: result, kind of gap, search ideas, on/off.
    Any edit clears an earlier approval."""
    r = await _report(db, report_id)
    edits = {b.trend_id: b for b in body}
    rows = []
    for row in r.coverage or []:
        b = edits.get(row.get("trend_id"))
        if b:
            row = {**row,
                   "result": b.result if b.result in RESULTS else row.get("result"),
                   "gap_kind": b.gap_kind if b.gap_kind in GAP_KINDS or b.gap_kind == "" else row.get("gap_kind", ""),
                   "search_ideas": [s.strip()[:80] for s in b.search_ideas if s.strip()][:8],
                   "on": bool(b.on)}
        rows.append(row)
    if rows != (r.coverage or []):
        r.coverage = rows
        r.gaps_approved_at = None
        r.updated_at = datetime.utcnow()
        await db.commit()
    return await _detail(db, r)


@router.post("/reports/{report_id}/coverage/approve")
async def approve_gaps(report_id: int, db: AsyncSession = Depends(get_db)):
    r = await _report(db, report_id)
    if r.coverage_status != "ready":
        raise HTTPException(status_code=409, detail="Run the coverage check first.")
    if not any(row.get("on") for row in r.coverage or []):
        raise HTTPException(status_code=409, detail="Switch on at least one theme to search.")
    r.gaps_approved_at = datetime.utcnow()
    await db.commit()
    return await _detail(db, r)
