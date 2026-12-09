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
from sqlalchemy import select, func, delete as sa_delete
from sqlalchemy.ext.asyncio import AsyncSession

from analysis.whitespace import CATEGORIES, GAP_KINDS, RESULTS, file_to_pages
from api.routes.instore_trends import list_sets
from database.db import get_db
from database.models import (InStoreCatalogueImage, InStoreCatalogueItem, InStoreTrend, InStoreTrendExample,
                             WsMarketTheme, WsMonth, WsRangeItem, WsRangeUpload, WsRec, WsReport, WsRun)

router = APIRouter()

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
ALLOWED_EXT = {"png", "jpg", "jpeg", "webp", "heic", "heif", "pdf"}


def _month_ok(month: str) -> str:
    try:
        datetime.strptime(month, "%Y-%m")
    except ValueError:
        raise HTTPException(status_code=400, detail="month must be YYYY-MM")
    return month


def _window_label(mw: Optional[int], run_at: Optional[datetime], period_month: Optional[str] = None) -> str:
    if period_month:
        return datetime.strptime(period_month, "%Y-%m").strftime("%b %Y")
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
        "period_month": s.period_month,
        "trend_count": s.trend_count, "item_count": s.item_count, "is_default": is_default,
        "label": " · ".join([
            s.country or "All countries", s.retailer or "All retailers", _window_label(s.months_window, s.run_at, s.period_month),
            f"run {s.run_at.strftime('%-d %b') if s.run_at else '?'}", f"{s.trend_count} trends",
        ]),
    }


COMBINED = 0   # WsMonth.analysis_report_id for "all retailer analyses, combined"


def _combined(sets, month: str, is_default: bool) -> Optional[dict]:
    """The month's per-retailer US analyses read together (2026-12-08): the
    latest Set per retailer for the month, or for the latest earlier month
    that has any (a range month before its photos are in)."""
    per = [s for s in sets if s.country == "US" and s.retailer and s.period_month and s.period_month <= month]
    if not per:
        return None
    period = month if any(s.period_month == month for s in per) else max(s.period_month for s in per)
    latest: dict[str, object] = {}
    for s in sorted((s for s in per if s.period_month == period), key=lambda s: s.run_at or datetime.min):
        latest[s.retailer] = s
    chosen = sorted(latest.values(), key=lambda s: s.retailer.lower())
    label_month = datetime.strptime(period, "%Y-%m").strftime("%b %Y")
    return {
        "kind": "combined", "report_id": COMBINED, "generation": 0, "period_month": period,
        "country": "US", "retailer": None, "months_window": None,
        "run_at": max((s.run_at for s in chosen if s.run_at), default=None).isoformat() if chosen else None,
        "trend_count": sum(s.trend_count for s in chosen), "item_count": sum(s.item_count for s in chosen),
        "is_default": is_default,
        "sets": [{"report_id": s.report_id, "generation": s.generation, "retailer": s.retailer} for s in chosen],
        "set_keys": ",".join(f"{s.report_id}-{s.generation}" for s in sorted(chosen, key=lambda s: (s.report_id, s.generation))),
        "label": f"US · All retailer analyses, combined · {label_month} · {len(chosen)} retailers · {sum(s.trend_count for s in chosen)} themes",
    }


async def _resolve_analysis(db: AsyncSession, month: str) -> Optional[dict]:
    """What this month compares against: the one chosen, else the month's
    per-retailer analyses combined (how In-store Trends is normally run),
    else US · all retailers · the latest Set that analysed that month
    (falling back to the latest such Set run in or before the month, then
    the latest US Set)."""
    sets = await list_sets(db)
    row = await db.get(WsMonth, month)
    if row and row.analysis_report_id == COMBINED:
        c = _combined(sets, month, False)
        if c:
            return c
    if row and row.analysis_report_id:
        for s in sets:
            if s.report_id == row.analysis_report_id and s.generation == row.analysis_generation:
                return _set_out(s, False)
    c = _combined(sets, month, True)
    if c:
        return c
    start = datetime.strptime(month, "%Y-%m")
    end = datetime(start.year + (start.month == 12), start.month % 12 + 1, 1)
    us_all = [s for s in sets if s.country == "US" and not s.retailer and s.run_at]
    for pool in ([s for s in us_all if s.period_month == month],
                 [s for s in us_all if start <= s.run_at < end], [s for s in us_all if s.run_at < end], us_all):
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
        **(await _ws_progress(db, r.id)),
    }


async def _ws_progress(db: AsyncSession, report_id: int) -> dict:
    """Step 3 at a glance for the month card: rounds, picks, anything running."""
    runs = (await db.execute(select(WsRun.status).where(WsRun.report_id == report_id))).scalars().all()
    picks = (await db.execute(select(WsRec.id).where(WsRec.report_id == report_id, WsRec.kind == "pick"))).scalars().all()
    return {"ws_rounds": len(runs), "ws_picks": len(picks), "ws_running": any(x in ("queued", "running") for x in runs)}


def _aldi_ids(row: dict, items: list) -> list[int]:
    """The ALDI range products a theme row names. Checks from 2026-12-07 store
    their ids; older ones are matched by product name in the free text."""
    valid = {i.id for i in items}
    ids = [i for i in (row.get("aldi_item_ids") or []) if i in valid]
    if ids or "aldi_item_ids" in row:
        return ids
    text = (row.get("aldi_match") or "").lower()
    if not text or text in ("none", "not checked"):
        return []
    return [i.id for i in items if i.name and len(i.name) >= 4 and i.name.lower() in text][:8]


async def _theme_retailers(db: AsyncSession, trend_ids: list) -> dict[int, list[dict]]:
    """Where each in-store theme was seen: retailers of its example photos,
    most first. A single-retailer analysis gives that retailer."""
    out: dict[int, list[dict]] = {}
    market = [-t for t in trend_ids if isinstance(t, int) and t < 0]
    if market:
        for mt in (await db.execute(select(WsMarketTheme).where(WsMarketTheme.id.in_(market)))).scalars().all():
            seen: dict[str, int] = {}
            for m in mt.members or []:
                if m.get("retailer"):
                    seen[m["retailer"]] = seen.get(m["retailer"], 0) + int(m.get("item_count") or 0)
            out[-mt.id] = [{"name": k, "count": 0, "items": v} for k, v in sorted(seen.items(), key=lambda kv: (-kv[1], kv[0]))]
    ids = [t for t in trend_ids if isinstance(t, int) and t > 0]
    if not ids:
        return out
    rows = (await db.execute(
        select(InStoreTrendExample.trend_id, InStoreCatalogueImage.retailer, func.count())
        .join(InStoreCatalogueItem, InStoreCatalogueItem.id == InStoreTrendExample.item_id)
        .join(InStoreCatalogueImage, InStoreCatalogueImage.id == InStoreCatalogueItem.image_id)
        .where(InStoreTrendExample.trend_id.in_(ids), InStoreCatalogueImage.retailer.isnot(None))
        .group_by(InStoreTrendExample.trend_id, InStoreCatalogueImage.retailer))).all()
    for tid, name, n in rows:
        if name and name.strip():
            out.setdefault(tid, []).append({"name": name.strip(), "count": int(n)})
    for v in out.values():
        v.sort(key=lambda x: (-x["count"], x["name"]))
    # Fall back to the trend's own Set scope when it has no example photos.
    missing = [t for t in ids if t not in out]
    if missing:
        for tid, ret in (await db.execute(select(InStoreTrend.id, InStoreTrend.retailer)
                                          .where(InStoreTrend.id.in_(missing)))).all():
            if ret:
                out[tid] = [{"name": ret, "count": 0}]
    return out


async def _detail(db: AsyncSession, r: WsReport) -> dict:
    uploads = (await db.execute(select(WsRangeUpload.id, WsRangeUpload.filename, WsRangeUpload.display_name,
                                       WsRangeUpload.page, WsRangeUpload.status, WsRangeUpload.error,
                                       WsRangeUpload.created_at)
                                .where(WsRangeUpload.report_id == r.id).order_by(WsRangeUpload.id))).all()
    items = (await db.execute(select(WsRangeItem).where(WsRangeItem.report_id == r.id)
                              .order_by(WsRangeItem.position, WsRangeItem.id))).scalars().all()
    out = await _summary(db, r)
    retailers = await _theme_retailers(db, [row.get("trend_id") for row in (r.coverage or [])])
    out.update({
        "uploads": [{"id": u.id, "filename": u.filename, "display_name": u.display_name or u.filename,
                     "page": u.page, "status": u.status, "error": u.error,
                     "image_url": f"/api/instore-whitespace/uploads/{u.id}/image"} for u in uploads],
        "items": [{"id": i.id, "upload_id": i.upload_id, "bbox": i.bbox, "name": i.name, "type": i.type,
                   "material": i.material, "colour": i.colour, "pattern": i.pattern, "theme": i.theme} for i in items],
        "coverage": [{**row, "aldi_item_ids": _aldi_ids(row, items), "retailers": retailers.get(row.get("trend_id"), [])}
                     for row in (r.coverage or [])],
        # Combined analyses: how many retailers were read, for "seen at N of M".
        "retailer_total": len((r.coverage_analysis or {}).get("sets") or []) or None,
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
            "trend_bible": await _trend_bible_out(db, month),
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
    row.analysis_generation = body.generation if body.report_id else None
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
        coverage_ws.delay(r.id, analysis["report_id"], analysis["generation"])   # 0, 0 = combined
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


# ── Step 3: white-space board (2026-11-30) ───────────────────────────────────

from sqlalchemy import desc as sa_desc, func as sa_func  # noqa: E402

from analysis.aldi_recommender import TEAMS  # noqa: E402
from analysis.ws_recommend import WS_TEAMS  # noqa: E402
from database.models import (  # noqa: E402
    InStoreCatalogueItem, InStoreTrendExample, WsFeedback, WsRec, WsRun, WsTrendBible,
)

WS_QUEUE_TIMEOUT_MIN = 10
WS_STUCK_TIMEOUT_MIN = 45      # a round searches several themes, so it runs longer than an ALDI Trends run


def _expire(run: WsRun, now: datetime) -> bool:
    start = run.started_at or run.created_at
    if run.status == "queued" and run.created_at and (now - run.created_at).total_seconds() > WS_QUEUE_TIMEOUT_MIN * 60:
        run.error = f"No worker picked this round up within {WS_QUEUE_TIMEOUT_MIN} minutes, so it was cancelled."
    elif run.status == "running" and start and (now - start).total_seconds() > WS_STUCK_TIMEOUT_MIN * 60:
        run.error = f"Stopped responding after {WS_STUCK_TIMEOUT_MIN} minutes, so it was cancelled."
    else:
        return False
    run.status, run.finished_at = "cancelled", now
    return True


def _rec_out(r: WsRec, fb: Optional[WsFeedback]) -> dict:
    return {
        "id": r.id, "trend_id": r.trend_id, "kind": r.kind, "position": r.position, "product_name": r.product_name,
        "retailer": r.retailer, "url": r.url, "price_usd": r.price_usd,
        "thumbnail_url": f"/api/instore-whitespace/ws-recs/{r.id}/thumbnail" if r.thumbnail else r.thumbnail_url,
        "variation_of": r.variation_of, "changed": r.changed, "change_note": r.change_note, "new_type": r.new_type,
        "how_it_matches": r.how_it_matches, "demand_evidence": r.demand_evidence, "fails": r.fails,
        "feedback": {"id": fb.id, "verdict": fb.verdict, "note": fb.note} if fb else None,
    }


@router.get("/reports/{report_id}/board")
async def get_board(report_id: int, team: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    r = await _report(db, report_id)
    teams = WS_TEAMS.get(r.category, ["sapana", "adrah"])
    team = team if team in teams else teams[0]
    runs = (await db.execute(select(WsRun).where(WsRun.report_id == report_id, WsRun.team == team)
                             .order_by(WsRun.round))).scalars().all()
    now = datetime.utcnow()
    if any([_expire(x, now) for x in runs]):
        await db.commit()
    recs = (await db.execute(select(WsRec.id, WsRec.run_id).where(WsRec.report_id == report_id, WsRec.team == team))).all()
    rec_rows = (await db.execute(select(WsRec).where(WsRec.report_id == report_id, WsRec.team == team)
                                 .order_by(WsRec.trend_id, WsRec.kind, WsRec.position))).scalars().all() if recs else []
    fbs = (await db.execute(select(WsFeedback).where(WsFeedback.report_id == report_id, WsFeedback.team == team)
                            .order_by(WsFeedback.id))).scalars().all()
    fb_by_rec = {f.rec_id: f for f in fbs if f.rec_id}
    by_run: dict[int, list] = {}
    for x in rec_rows:
        by_run.setdefault(x.run_id, []).append(_rec_out(x, fb_by_rec.get(x.id)))
    themes = [t for t in (r.coverage or []) if t.get("on")]
    # Up to 4 in-store example photos per theme, as evidence.
    examples: dict[int, list[int]] = {}
    # Market themes (negative ids) use their member retailer themes' photos,
    # one retailer at a time so the examples span stores.
    member_of: dict[int, list[int]] = {}
    market = [-t["trend_id"] for t in themes if t["trend_id"] < 0]
    if market:
        for mt in (await db.execute(select(WsMarketTheme).where(WsMarketTheme.id.in_(market)))).scalars().all():
            member_of[-mt.id] = [m["trend_id"] for m in (mt.members or []) if m.get("trend_id")]
    ids = [t["trend_id"] for t in themes if t["trend_id"] > 0] + [m for v in member_of.values() for m in v]
    if ids:
        ex = (await db.execute(
            select(InStoreTrendExample.trend_id, InStoreTrendExample.item_id)
            .join(InStoreCatalogueItem, InStoreCatalogueItem.id == InStoreTrendExample.item_id)
            .where(InStoreTrendExample.trend_id.in_(ids), InStoreCatalogueItem.cropped_file_path.isnot(None))
            .order_by(InStoreTrendExample.trend_id, sa_desc(InStoreTrendExample.relevance_score)))).all()
        for tid, iid in ex:
            if len(examples.setdefault(tid, [])) < 4:
                examples[tid].append(iid)
    for mid, members in member_of.items():
        pools = [examples.get(m, []) for m in members]
        picked: list[int] = []
        for k in range(4):
            for pool in pools:
                if k < len(pool) and len(picked) < 4:
                    picked.append(pool[k])
        examples[mid] = picked
    theme_retailers = await _theme_retailers(db, [t["trend_id"] for t in themes])
    # Each example's full shelf photo, for the click-to-enlarge viewer (2026-12-09).
    shown_items = {i for t in themes for i in examples.get(t["trend_id"], [])}
    photo_of: dict[int, dict] = {}
    if shown_items:
        for iid, img_id, ret in (await db.execute(
                select(InStoreCatalogueItem.id, InStoreCatalogueImage.id, InStoreCatalogueImage.retailer)
                .join(InStoreCatalogueImage, InStoreCatalogueImage.id == InStoreCatalogueItem.image_id)
                .where(InStoreCatalogueItem.id.in_(shown_items)))).all():
            photo_of[iid] = {"crop": f"/api/instore-catalogue/items/{iid}/image",
                             "full": f"/api/instore-catalogue/images/{img_id}/file", "retailer": ret}
    return {
        "report_id": r.id, "category": r.category, "label": CATEGORIES[r.category]["label"], "month": r.month,
        "gaps_approved_at": r.gaps_approved_at.isoformat() if r.gaps_approved_at else None,
        "team": team,
        "teams": [{"key": k, "label": TEAMS[k]["label"],
                   "families": (["candles"] if k == "fragrance" else TEAMS[k]["families"])} for k in teams],
        "themes": [{**t, "examples": [f"/api/instore-catalogue/items/{i}/image" for i in examples.get(t["trend_id"], [])],
                    "example_photos": [photo_of[i] for i in examples.get(t["trend_id"], []) if i in photo_of],
                    "retailers": theme_retailers.get(t["trend_id"], [])}
                   for t in themes],
        "retailer_total": len((r.coverage_analysis or {}).get("sets") or []) or None,
        "runs": [{"id": x.id, "round": x.round, "status": x.status, "progress": x.progress or {}, "stats": {k: v for k, v in (x.stats or {}).items() if k != "queries"},
                  "cost_usd": round(float(x.cost_usd or 0), 2), "searches": x.searches, "fetches": x.fetches, "error": x.error,
                  "created_at": x.created_at.isoformat() if x.created_at else None,
                  "started_at": x.started_at.isoformat() if x.started_at else None,
                  "finished_at": x.finished_at.isoformat() if x.finished_at else None,
                  "recs": by_run.get(x.id, [])} for x in runs],
    }


class RunBody(BaseModel):
    team: str


@router.post("/reports/{report_id}/runs", status_code=202)
async def start_round(report_id: int, body: RunBody, db: AsyncSession = Depends(get_db)):
    r = await _report(db, report_id)
    teams = WS_TEAMS.get(r.category, [])
    if body.team not in teams:
        raise HTTPException(status_code=400, detail=f"team must be one of {teams}")
    if not r.gaps_approved_at:
        raise HTTPException(status_code=409, detail="Approve the gaps (step 2) first.")
    if not any(t.get("on") for t in r.coverage or []):
        raise HTTPException(status_code=409, detail="No themes are switched on in step 2.")
    runs = (await db.execute(select(WsRun).where(WsRun.report_id == report_id, WsRun.team == body.team))).scalars().all()
    now = datetime.utcnow()
    for x in runs:
        _expire(x, now)
    if any(x.status in ("queued", "running") for x in runs):
        await db.commit()
        raise HTTPException(status_code=409, detail="A search is already running for this team.")
    run = WsRun(report_id=report_id, team=body.team, round=max([x.round for x in runs] or [0]) + 1, status="queued")
    db.add(run)
    await db.commit()
    from tasks.ws_tasks import run_ws_round
    try:
        run_ws_round.delay(run.id)
    except Exception as exc:  # noqa: BLE001
        run.status, run.error = "failed", f"Could not queue the search: {exc}"
        await db.commit()
        raise HTTPException(status_code=503, detail="Worker queue unavailable — try again in a minute")
    return {"id": run.id, "round": run.round, "status": run.status}


@router.post("/ws-runs/{run_id}/cancel")
async def cancel_round(run_id: int, db: AsyncSession = Depends(get_db)):
    run = await db.get(WsRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Round not found")
    if run.status not in ("queued", "running"):
        raise HTTPException(status_code=409, detail=f"Round is already {run.status}")
    run.status, run.error, run.finished_at = "cancelled", "Cancelled.", datetime.utcnow()
    await db.commit()
    return {"id": run.id, "status": run.status}


@router.delete("/ws-runs/{run_id}")
async def delete_round(run_id: int, db: AsyncSession = Depends(get_db)):
    """Delete a round and its products; Good / Bad marks are kept (rec_id SET NULL)."""
    run = await db.get(WsRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Round not found")
    if run.status in ("queued", "running"):
        raise HTTPException(status_code=409, detail="This round is still running — cancel it first")
    rec_ids = (await db.execute(select(WsRec.id).where(WsRec.run_id == run_id))).scalars().all()
    if rec_ids:
        from sqlalchemy import update as sa_update
        await db.execute(sa_update(WsFeedback).where(WsFeedback.rec_id.in_(rec_ids)).values(rec_id=None))
    await db.execute(sa_delete(WsRec).where(WsRec.run_id == run_id))
    await db.execute(sa_delete(WsRun).where(WsRun.id == run_id))
    await db.commit()
    return {"deleted": run_id}


class WsFeedbackBody(BaseModel):
    verdict: str
    note: Optional[str] = None


@router.post("/ws-recs/{rec_id}/feedback")
async def ws_feedback(rec_id: int, body: WsFeedbackBody, db: AsyncSession = Depends(get_db)):
    """One Good / Bad per product; a later save updates it."""
    verdict = (body.verdict or "").strip().lower()
    if verdict not in ("good", "bad"):
        raise HTTPException(status_code=400, detail="verdict must be 'good' or 'bad'")
    r = await db.get(WsRec, rec_id)
    if not r:
        raise HTTPException(status_code=404, detail="Product not found")
    note = (body.note or "").strip()[:1000] or None
    fb = (await db.execute(select(WsFeedback).where(WsFeedback.rec_id == rec_id).order_by(sa_desc(WsFeedback.id)))).scalars().first()
    if fb:
        fb.verdict, fb.note = verdict, note
    else:
        fb = WsFeedback(rec_id=rec_id, report_id=r.report_id, team=r.team, trend_id=r.trend_id, verdict=verdict, note=note,
                        product_name=r.product_name, retailer=r.retailer, url=r.url, kind=r.kind, fails=r.fails)
        db.add(fb)
    await db.commit()
    return {"id": fb.id, "verdict": fb.verdict, "note": fb.note}


@router.delete("/ws-feedback/{feedback_id}")
async def undo_ws_feedback(feedback_id: int, db: AsyncSession = Depends(get_db)):
    fb = await db.get(WsFeedback, feedback_id)
    if not fb:
        raise HTTPException(status_code=404, detail="Feedback not found")
    await db.delete(fb)
    await db.commit()
    return {"deleted": feedback_id}


@router.get("/ws-recs/{rec_id}/thumbnail")
async def ws_thumbnail(rec_id: int, db: AsyncSession = Depends(get_db)):
    r = await db.get(WsRec, rec_id)
    if not r or not r.thumbnail:
        raise HTTPException(status_code=404, detail="No thumbnail")
    return Response(content=bytes(r.thumbnail), media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


# ── Trend Bible (optional) ───────────────────────────────────────────────────

@router.post("/months/{month}/trend-bible", status_code=202)
async def upload_trend_bible(month: str, file: UploadFile = File(...), db: AsyncSession = Depends(get_db)):
    _month_ok(month)
    name = (file.filename or "trend-bible").strip()[:300]
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in ("pdf", "png", "jpg", "jpeg", "webp"):
        raise HTTPException(status_code=400, detail="Upload the Trend Bible as a PDF (or an image)")
    data = await file.read()
    if len(data) > 60 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Larger than 60 MB")
    tb = WsTrendBible(month=month, filename=name, display_name=name, data=data, status="pending")
    db.add(tb)
    await db.commit()
    from tasks.ws_tasks import summarise_ws_trend_bible
    try:
        summarise_ws_trend_bible.delay(tb.id)
    except Exception as exc:  # noqa: BLE001
        tb.status, tb.error = "failed", f"Could not queue: {exc}"
        await db.commit()
    return await _trend_bible_out(db, month)


@router.delete("/trend-bibles/{tb_id}")
async def delete_trend_bible(tb_id: int, db: AsyncSession = Depends(get_db)):
    tb = await db.get(WsTrendBible, tb_id)
    if not tb:
        raise HTTPException(status_code=404, detail="Not found")
    month = tb.month
    await db.delete(tb)
    await db.commit()
    return await _trend_bible_out(db, month)


async def _trend_bible_out(db: AsyncSession, month: str) -> Optional[dict]:
    tb = (await db.execute(select(WsTrendBible.id, WsTrendBible.display_name, WsTrendBible.status, WsTrendBible.notes,
                                  WsTrendBible.error).where(WsTrendBible.month == month)
                           .order_by(sa_desc(WsTrendBible.id)))).first()
    return {"id": tb.id, "name": tb.display_name, "status": tb.status, "notes": tb.notes, "error": tb.error} if tb else None
