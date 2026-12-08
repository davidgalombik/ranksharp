"""Worker tasks for In-store White Space, steps 1 and 2 (2026-11-29).

Routed to the "reports" queue (celery_app.task_routes), like ALDI Trends
runs, so a catalogue backlog on "aldi" never holds them up.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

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
            market = None
            if analysis_report_id == 0:
                # The month's retailer analyses, combined into market themes.
                market = _market_themes(db, report)
                theme_dicts = [_market_dict(mt) for mt in market]
            else:
                tr = db.get(InStoreTrendReport, analysis_report_id)
                if not tr:
                    raise RuntimeError("The in-store analysis chosen for this month no longer exists.")
                trends = db.execute(sa_select(InStoreTrend).where(
                    InStoreTrend.week_start == tr.week_start, InStoreTrend.generation == analysis_generation)
                    .order_by(InStoreTrend.item_count.desc())).scalars().all()
                theme_dicts = [{"id": t.id, "name": t.name, "category": t.category, "description": t.description,
                                "momentum": t.momentum, "item_count": t.item_count,
                                "dominant_colours": t.dominant_colours, "dominant_materials": t.dominant_materials,
                                "dominant_patterns": t.dominant_patterns, "dominant_styles": t.dominant_styles}
                               for t in trends]
            if not theme_dicts:
                raise RuntimeError("The chosen in-store analysis has no trends.")
            items = db.execute(sa_select(WsRangeItem).where(WsRangeItem.report_id == report_id)
                               .order_by(WsRangeItem.position)).scalars().all()
            rows = asyncio.run(ws.coverage_check(
                report.category, month_label(report.month),
                [{"id": i.id, "name": i.name, "type": i.type, "material": i.material, "colour": i.colour,
                  "pattern": i.pattern, "theme": i.theme} for i in items],
                theme_dicts,
                ref_id=report_id,
            ))
            if market is not None:
                # Strength = how many retailers showed it. A look seen at one
                # store stays listed but starts switched off.
                by_id = {-mt.id: mt for mt in market}
                for row in rows:
                    mt = by_id.get(row["trend_id"])
                    if mt:
                        row["retailer_count"] = mt.retailer_count
                        row["on"] = bool(row.get("on")) and mt.retailer_count >= 2
                order = {"thin": 0, "gap": 1, "covered": 2, "no_fit": 3}
                rows.sort(key=lambda x: (order.get(x["result"], 9), -int(x.get("retailer_count") or 0),
                                         -int(x.get("item_count") or 0)))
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


# ── Combined retailer analyses (2026-12-08) ──────────────────────────────────

def _top(values: list, n: int = 6) -> list:
    counts: dict[str, int] = {}
    for v in values:
        if v:
            counts[str(v)] = counts.get(str(v), 0) + 1
    return [k for k, _ in sorted(counts.items(), key=lambda kv: -kv[1])][:n]


def _market_themes(db, report) -> list:
    """The market themes for the retailer analyses this check compares
    against: reused when the same analyses were already merged (the three
    category reports share one merge), else merged now."""
    import uuid
    from database.models import WsMarketTheme
    a = report.coverage_analysis or {}
    sets, key, period = a.get("sets") or [], a.get("set_keys") or "", a.get("period_month") or report.month
    if not sets:
        raise RuntimeError("No retailer analyses to combine for this month.")
    existing = db.execute(sa_select(WsMarketTheme).where(WsMarketTheme.set_keys == key)
                          .order_by(WsMarketTheme.id)).scalars().all()
    if existing:
        batch = existing[0].batch
        return [m for m in existing if m.batch == batch]

    trends: list = []
    for s in sets:
        tr = db.get(InStoreTrendReport, s["report_id"])
        if not tr:
            continue
        trends += db.execute(sa_select(InStoreTrend).where(
            InStoreTrend.week_start == tr.week_start, InStoreTrend.generation == s["generation"])).scalars().all()
    if not trends:
        raise RuntimeError("The month's retailer analyses have no trends.")
    by_id = {t.id: t for t in trends}
    dicts = [{"id": t.id, "retailer": t.retailer, "name": t.name, "category": t.category,
              "description": t.description, "momentum": t.momentum, "item_count": t.item_count,
              "dominant_colours": t.dominant_colours, "dominant_materials": t.dominant_materials,
              "dominant_patterns": t.dominant_patterns, "dominant_styles": t.dominant_styles} for t in trends]
    groups = asyncio.run(ws.merge_retailer_themes(dicts, month_label(period), ref_id=report.id))
    total = len({t.retailer for t in trends if t.retailer})
    batch = uuid.uuid4().hex
    out = []
    for g in groups:
        members = [by_id[i] for i in g["members"] if i in by_id]
        if not members:
            continue
        mt = WsMarketTheme(
            period_month=period, country="US", set_keys=key, batch=batch, name=g["name"][:300],
            category=(g["category"] or "theme")[:60], description=g["description"],
            members=[{"trend_id": m.id, "retailer": m.retailer, "name": m.name, "item_count": m.item_count}
                     for m in members],
            retailer_count=len({m.retailer for m in members if m.retailer}), retailer_total=total,
            item_count=sum(int(m.item_count or 0) for m in members),
            dominant_colours=_top([v for m in members for v in (m.dominant_colours or [])]),
            dominant_materials=_top([v for m in members for v in (m.dominant_materials or [])]),
            dominant_patterns=_top([v for m in members for v in (m.dominant_patterns or [])]),
            dominant_styles=_top([v for m in members for v in (m.dominant_styles or [])]),
        )
        db.add(mt)
        out.append(mt)
    db.commit()
    log.info("ws_market_themes_merged", report_id=report.id, retailer_themes=len(trends), market_themes=len(out))
    return out


def _market_dict(mt) -> dict:
    stores = sorted({m["retailer"] for m in (mt.members or []) if m.get("retailer")})
    return {"id": -mt.id, "name": mt.name, "category": mt.category,
            "description": f"{mt.description} Seen at {mt.retailer_count} of {mt.retailer_total} retailers: "
                           f"{', '.join(stores[:12])}{' and more' if len(stores) > 12 else ''}.",
            "momentum": None, "item_count": mt.item_count,
            "dominant_colours": mt.dominant_colours, "dominant_materials": mt.dominant_materials,
            "dominant_patterns": mt.dominant_patterns, "dominant_styles": mt.dominant_styles}


# ── Step 3: white-space search (2026-11-30) ──────────────────────────────────

def _prefs(db, team: str) -> dict:
    from database.models import AldiTeamPreference
    p = db.get(AldiTeamPreference, team)
    return {"memo": (p.memo if p else "") or "", "price_min": p.price_min if p else 15.0,
            "price_max": p.price_max if p else 60.0, "learned_rules": (p.learned_rules if p else "") or ""}


def _retailers(db) -> list[dict]:
    from analysis import aldi_recommender as rec
    from database.models import AldiPreferredRetailer
    rows = db.execute(sa_select(AldiPreferredRetailer)).scalars().all()
    return [{"name": r.name, "domain": r.domain, "tier": r.tier, "priority": r.priority, "active": r.active}
            for r in rows] or rec.PREFERRED_RETAILERS


def _theme_history(db, run, trend_id: int) -> tuple[list, list, list, list]:
    """(shown, feedback, rejected, previous queries) for one team and theme."""
    from database.models import WsFeedback, WsRec, WsRun
    recs = db.execute(sa_select(WsRec).where(WsRec.report_id == run.report_id, WsRec.team == run.team,
                                             WsRec.trend_id == trend_id, WsRec.run_id != run.id)).scalars().all()
    fbs = db.execute(sa_select(WsFeedback).where(WsFeedback.report_id == run.report_id, WsFeedback.team == run.team,
                                                 WsFeedback.trend_id == trend_id).order_by(WsFeedback.id)).scalars().all()
    latest = {}
    for f in fbs:
        latest[f.rec_id or -f.id] = f
    good_near = {f.rec_id for f in latest.values() if f.verdict == "good" and f.kind == "near_miss"}
    # Everything listed before counts as shown, except near misses the team
    # marked Good: those may come back as picks.
    shown = [{"product_name": r.product_name, "url": r.url, "retailer": r.retailer} for r in recs if r.id not in good_near]
    feedback = [{"verdict": f.verdict, "note": f.note, "product_name": f.product_name, "retailer": f.retailer,
                 "kind": f.kind or "pick", "fails": f.fails} for f in latest.values()]
    from analysis.aldi_recommender import url_hash
    rejected = [{"product_name": f.product_name, "retailer": f.retailer, "url": f.url, "url_hash": url_hash(f.url)}
                for f in latest.values() if f.verdict == "bad" and f.url]
    prev = []
    for r in db.execute(sa_select(WsRun).where(WsRun.report_id == run.report_id, WsRun.team == run.team,
                                                WsRun.id != run.id)).scalars().all():
        prev += ((r.stats or {}).get("queries") or {}).get(str(trend_id), [])
    return shown, feedback, rejected, prev


@app.task(bind=True, max_retries=0)
def run_ws_round(self, run_id: int) -> dict:
    """Search every approved theme of a category report for one team."""
    import copy
    import time
    from analysis import aldi_recommender as rec
    from analysis import ws_recommend as wr
    from config import settings
    from database.models import WsMonth, WsRec, WsRun, WsTrendBible

    db = _get_session()
    try:
        run = db.get(WsRun, run_id)
        if not run or run.status != "queued":
            return {"status": "skipped"}
        report = db.get(WsReport, run.report_id)
        run.status, run.started_at = "running", datetime.utcnow()
        themes = [t for t in (report.coverage or []) if t.get("on")]
        progress = {"themes": [{"trend_id": t["trend_id"], "name": t["theme"], "state": "queued"} for t in themes]}
        run.progress = copy.deepcopy(progress)
        db.commit()

        trends = {t.id: t for t in db.execute(sa_select(InStoreTrend).where(
            InStoreTrend.id.in_([t["trend_id"] for t in themes if t["trend_id"] > 0] or [0]))).scalars().all()}
        from database.models import WsMarketTheme
        market_ids = [-t["trend_id"] for t in themes if t["trend_id"] < 0]
        for mt in (db.execute(sa_select(WsMarketTheme).where(WsMarketTheme.id.in_(market_ids))).scalars().all()
                   if market_ids else []):
            d = _market_dict(mt)   # a copy: carries "seen at N retailers" into the search, never saved
            trends[-mt.id] = SimpleNamespace(description=d["description"], dominant_colours=d["dominant_colours"],
                                             dominant_materials=d["dominant_materials"])
        items = [{"name": i.name, "type": i.type, "material": i.material, "colour": i.colour, "pattern": i.pattern}
                 for i in db.execute(sa_select(WsRangeItem).where(WsRangeItem.report_id == report.id)
                                     .order_by(WsRangeItem.position)).scalars().all()]
        tb = db.execute(sa_select(WsTrendBible).where(WsTrendBible.month == report.month, WsTrendBible.status == "done")
                        .order_by(WsTrendBible.id.desc())).scalars().first()
        prefs, retailers = _prefs(db, run.team), _retailers(db)
        last = {"t": 0.0}

        def save_progress(force: bool = False):
            now = time.monotonic()
            if not force and now - last["t"] < 1.5:
                return
            last["t"] = now
            run.progress = copy.deepcopy(progress)
            db.commit()

        def cancelled() -> bool:
            status = db.execute(sa_select(WsRun.status).where(WsRun.id == run_id)).scalar()
            return status == "cancelled"

        queries_by_theme: dict[str, list[str]] = {}
        totals = {"themes_done": 0, "themes_failed": 0, "picks": 0}

        async def one(i: int, theme: dict, sem):
            async with sem:
                entry = progress["themes"][i]
                if cancelled():
                    entry["state"] = "cancelled"
                    return
                t = trends.get(theme["trend_id"])
                tdict = {"description": t.description if t else "", "dominant_colours": t.dominant_colours if t else [],
                         "dominant_materials": t.dominant_materials if t else []}
                shown, feedback, rejected, prev = _theme_history(db, run, theme["trend_id"])
                ctx = wr.build_context(run_id=run.id, category=report.category, team=run.team, theme=theme, trend=tdict,
                                       items=items, trend_bible=tb.notes if tb else None, prefs=prefs,
                                       retailers=retailers, shown=shown, feedback=feedback, rejected=rejected,
                                       previous_queries=prev)
                entry["state"] = "planning"
                save_progress(True)

                def on_stage(state, info):
                    entry["state"] = state
                    entry.update(info)
                    save_progress(state != entry.get("_last"))
                    entry["_last"] = state

                try:
                    out = await wr.search_theme(ctx, on_stage)
                except Exception as exc:  # noqa: BLE001 — one theme failing never sinks the round
                    log.error("ws_theme_failed", run_id=run_id, trend_id=theme["trend_id"], error=str(exc))
                    entry["state"], entry["error"] = "failed", str(exc)[:200]
                    totals["themes_failed"] += 1
                    save_progress(True)
                    return
                queries_by_theme[str(theme["trend_id"])] = out["queries"]
                images = await asyncio.gather(*(rec.resolve_thumbnail(x["cand"]["url"], x["cand"].get("og_image"),
                                                                      (x["cand"]["facts"] or {}).get("image_url"))
                                                for x in out["picks"] + out["near_misses"]))
                rows = [(p, "pick") for p in out["picks"]] + [(m, "near_miss") for m in out["near_misses"]]
                for pos, ((x, kind), (thumb, img_url)) in enumerate(zip(rows, images), 1):
                    c, f = x["cand"], x["cand"]["facts"] or {}
                    name, tier = rec.retailer_for_domain(c.get("domain") or "", ctx.retailers)
                    extra = wr.pick_fields(x) if kind == "pick" else {"how_it_matches": x.get("note")}
                    db.add(WsRec(run_id=run.id, report_id=report.id, team=run.team, trend_id=theme["trend_id"],
                                 theme_name=theme["theme"][:300], kind=kind, position=pos,
                                 product_name=(f.get("product_name") or c.get("title") or c["url"])[:300],
                                 retailer=(name or f.get("retailer") or c.get("domain") or "")[:120] or None,
                                 retailer_tier=tier, url=c["url"], price_usd=f.get("price_usd"),
                                 thumbnail=thumb, thumbnail_url=img_url,
                                 fails=x.get("fails") if kind == "near_miss" else None, **extra))
                entry.pop("_last", None)
                entry.update({"state": "done", "picks": len(out["picks"]), **out["stats"]})
                totals["themes_done"] += 1
                totals["picks"] += len(out["picks"])
                save_progress(True)

        async def main():
            sem = asyncio.Semaphore(max(1, settings.ws_theme_concurrency))
            await asyncio.gather(*(one(i, t, sem) for i, t in enumerate(themes)))

        asyncio.run(main())
        run = db.get(WsRun, run_id)
        from sqlalchemy import text as sa_text
        row = db.execute(sa_text("select coalesce(sum(cost_usd),0), coalesce(sum(web_searches),0), coalesce(sum(web_fetches),0) "
                                 "from llm_calls where ref_type='ws_run' and ref_id=:rid"), {"rid": run_id}).one()
        run.cost_usd, run.searches, run.fetches = float(row[0]), int(row[1]), int(row[2])
        for e in progress["themes"]:
            e.pop("_last", None)
        run.progress = copy.deepcopy(progress)
        run.stats = {**totals, "queries": queries_by_theme}
        if run.status != "cancelled":
            run.status = "failed" if themes and totals["themes_done"] == 0 else "done"
            run.error = "Every theme failed; see the progress for each." if run.status == "failed" else None
        run.finished_at = datetime.utcnow()
        db.commit()
        log.info("ws_round_done", run_id=run_id, **totals, cost=run.cost_usd)
        return {"status": run.status, **totals}
    except Exception as exc:  # noqa: BLE001
        log.error("ws_round_failed", run_id=run_id, error=str(exc))
        db.rollback()
        from database.models import WsRun as _R
        r = db.get(_R, run_id)
        if r:
            r.status, r.error, r.finished_at = "failed", f"{type(exc).__name__}: {exc}"[:500], datetime.utcnow()
            db.commit()
        return {"status": "failed"}
    finally:
        db.close()


@app.task(bind=True, max_retries=0)
def summarise_ws_trend_bible(self, tb_id: int) -> dict:
    """Read an uploaded Trend Bible into short seasonal directions."""
    from analysis import ws_recommend as wr
    from database.models import WsTrendBible
    db = _get_session()
    try:
        tb = db.get(WsTrendBible, tb_id)
        if not tb:
            return {"status": "not_found"}
        try:
            pages = wr.trend_bible_pages(tb.data, tb.filename)
            tb.notes = asyncio.run(wr.summarise_trend_bible(pages, ref_id=tb_id))
            tb.status, tb.error = "done", None
        except Exception as exc:  # noqa: BLE001
            log.error("ws_trend_bible_failed", tb_id=tb_id, error=str(exc))
            tb.status, tb.error = "failed", str(exc)[:500]
        db.commit()
        return {"status": tb.status}
    finally:
        db.close()
