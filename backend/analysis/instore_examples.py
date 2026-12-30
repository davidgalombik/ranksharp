"""Example photos for an in-store trend (2026-12-29).

Examples used to be a random sample of the clusters Claude said support a
trend. Clusters are groups of similar-looking items, so a cross-cutting
trend ("Gold metallic accents") drew photos of items that were not gold at
all. Now every candidate item is scored against the trend's own attributes
(the colours, materials, patterns and styles Claude gave it, and the
attributes the photo reading gave each item), and only items that carry the
trend's defining attribute, and only hero items (the product the photo is
about), are shown, best first, one per shelf
photo, and one photo per product per retailer (the same product shot on
two visits is a duplicate). Since 2026-12-30 a vision check (one Sonnet call per
trend) keeps only the shortlisted crops that show the trend; see below.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Iterable, Optional

import structlog
from sqlalchemy import and_, delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

log = structlog.get_logger()

MAX_EXAMPLES = 12
PER_PHOTO = 1          # one crop per shelf photo (2026-12-29): two crops of one photo, or a
                       # missing crop falling back to the whole photo, looked like duplicates

# Words too vague to count as a match on their own ("light blue" vs "light pink").
GENERIC = {
    "light", "dark", "soft", "warm", "cool", "deep", "pale", "bright", "natural", "mixed", "multi",
    "multicolor", "multicolour", "tone", "toned", "finish", "style", "look", "accent", "accents",
    "classic", "modern", "simple", "elevated", "rich", "neutral", "colour", "color", "print", "and",
    "with", "the", "for", "connector", "trend", "theme", "items", "products", "decor", "home",
    # Words trend names use about the trend itself, not the product (2026-12-29).
    "new", "emerging", "emerge", "dominant", "story", "capsule", "noted", "prominent", "strong", "focus",
    "shifting", "alongside", "across", "led", "lingering", "spanning", "everywhere", "statement",
}

# The trend's category says which attribute defines it.
KEY_GROUP = {"colour": "colours", "color": "colours", "material": "materials",
             "pattern": "patterns", "style": "styles"}


def _stem(t: str) -> str:
    """tumblers → tumbler, glasses → glass, boxes → box (both sides alike)."""
    if t.endswith("ies") and len(t) > 4:
        return t[:-3] + "y"
    if t.endswith(("sses", "xes", "ches", "shes")):
        return t[:-2]
    if t.endswith("s") and not t.endswith("ss") and len(t) > 3:
        return t[:-1]
    return t


def _tokens(s: str) -> set[str]:
    return {_stem(t) for t in re.findall(r"[a-z]+", (s or "").lower()) if len(t) >= 3 and t not in GENERIC}


# Crops covering more than this share of the shelf photo are a table or a
# wall, not a product, and read as an unrelated photo on the trend card.
MAX_CROP_AREA = 0.5


def _crop_area(item) -> float:
    b = getattr(item, "bbox", None)
    try:
        return float(b[2]) * float(b[3]) if b and len(b) == 4 else 0.0
    except (TypeError, ValueError):
        return 0.0


def _matches(trend_vals: Iterable[str], item_vals: Iterable[str]) -> int:
    """How many of the trend's values the item carries: whole-phrase
    containment either way ("gold" ~ "antique gold"), or a shared
    meaningful word ("brass gold" ~ "gold")."""
    item_vals = [str(v).lower().strip() for v in item_vals or [] if v]
    if not item_vals:
        return 0
    item_tokens = set().union(*(_tokens(v) for v in item_vals))
    n = 0
    for tv in trend_vals or []:
        tv = str(tv).lower().strip()
        if not tv:
            continue
        if any(tv in iv or iv in tv for iv in item_vals) or (_tokens(tv) & item_tokens):
            n += 1
    return n


def score_item(trend: dict, item, supporting: bool) -> tuple[float, bool]:
    """(score, qualifies) for one catalogue item against a trend.
    `trend` has name, category and dominant_* lists. An item qualifies when
    it carries the trend's defining attribute (its category's group). For a
    product-form trend ("Printed travel tumblers") the item must be that
    product: a name word or the taxonomy matches. For season / theme trends
    it needs a word of the trend's name ("year", "harvest") in the product's
    name, segment or style tags. (2026-12-29)"""
    groups = {
        "colours": (trend.get("dominant_colours") or [], item.colours or []),
        "materials": (trend.get("dominant_materials") or [], item.materials or []),
        "patterns": (trend.get("dominant_patterns") or [], item.patterns or []),
        "styles": (trend.get("dominant_styles") or [], item.style_tags or []),
    }
    key = KEY_GROUP.get(str(trend.get("category") or "").lower())
    score, key_hit, non_colour = 0.0, 0, 0
    for g, (tv, iv) in groups.items():
        m = _matches(tv, iv)
        score += m * (3.0 if g == key else 1.0)
        if g == key:
            key_hit = m
        if g != "colours":
            non_colour += m
    # Taxonomy: "Tabletop > Serveware" vs the item's category / subcategory.
    tax_item = [x for x in (getattr(item, "category", None), getattr(item, "subcategory", None),
                            getattr(item, "product_segment", None)) if x]
    tax_hit = _matches([p.strip() for t in (trend.get("dominant_taxonomy") or []) for p in str(t).split(">")],
                       tax_item)
    score += 0.5 * tax_hit
    # The trend's name words in the product name or its segment
    # ("tumbler", "gingerbread", "tartan").
    item_words = _tokens(getattr(item, "product_name", "") or "") | _tokens(getattr(item, "product_segment", "") or "") \
        | _tokens(getattr(item, "subcategory", "") or "") \
        | set().union(set(), *(_tokens(str(v)) for v in (item.style_tags or []) + (item.patterns or [])))
    name_hits = _tokens(trend.get("name", "")) & item_words
    score += 2.0 * len(name_hits)
    # Product words from the trend's description ("led by black-and-gold party
    # kits, champagne flutes, foil balloons"), minus its colours (a gold
    # anything would otherwise count). Two are needed,
    # so one stray word ("Christmas" in "alongside the Christmas story")
    # is not enough. (2026-12-29)
    attr_words = set().union(set(), *(_tokens(str(v)) for v in (trend.get("dominant_colours") or [])))
    desc_hits = (_tokens(trend.get("description", "")) - attr_words) & item_words
    score += 1.0 * len(desc_hits)
    if supporting:
        score += 1.0
    if getattr(item, "prominence", None) == "hero":
        score += 0.5
    cat = str(trend.get("category") or "").lower()
    if key and groups[key][0]:
        qualifies = key_hit >= 1
    elif cat in ("product_form", "form", "shape", "product"):
        qualifies = bool(name_hits) or tax_hit >= 1 or len(desc_hits) >= 2
    else:
        # Season / theme trends ("New Year's Eve", "Autumn harvest") need the
        # occasion itself in the product's name, segment or style tags:
        # shared materials or colours (metal ~ metallic) are not enough.
        qualifies = bool(name_hits) or len(desc_hits) >= 2
    if _crop_area(item) > MAX_CROP_AREA:
        qualifies, score = False, score - 5.0
    return score, qualifies


def _product_key(item, image) -> str:
    """Same product at the same retailer, whatever the photo: lower-cased
    product name, letters and digits only."""
    name = re.sub(r"[^a-z0-9]+", " ", (getattr(item, "product_name", "") or "").lower()).strip()
    return f"{(getattr(image, 'retailer', None) or '').lower()}|{name}" if name else ""


def select_examples(trend: dict, candidates: list[dict], supporting_ids: set[int], used_ids: set[int],
                    max_n: int = MAX_EXAMPLES, evidence_ids: Optional[list[int]] = None,
                    prominence: str = "hero") -> list[int]:
    """Item ids to show for a trend, best first. `candidates` are
    {"item", "image"} dicts (every analysed item in the run's scope);
    `supporting_ids` the items of the clusters Claude cited; `evidence_ids`
    the products Claude named as proof of the trend, shown first (no
    attribute test: Claude saw them), still one per photo and product."""
    evidence = [i for i in (evidence_ids or [])]
    by_id = {c["item"].id: c for c in candidates}
    # Only hero items (2026-12-29): the product the photo is about, not one
    # in the background. A trend with no hero match shows fewer photos.
    # And only items with a crop: the card shows crops, not shelf photos.
    # `prominence` "main" is the fallback tier when no hero item qualifies
    # (2026-12-30): baskets on a lower shelf under a featured display are
    # labelled main, not hero.
    candidates = [c for c in candidates if getattr(c["item"], "prominence", None) == prominence
                  and getattr(c["item"], "cropped_file_path", True)]
    scored = []
    for c in candidates:
        it = c["item"]
        s, ok = score_item(trend, it, it.id in supporting_ids)
        scored.append((s, ok, it.id, getattr(c.get("image"), "id", None) or getattr(it, "image_id", None),
                       _product_key(it, c.get("image"))))
    scored.sort(key=lambda x: (-x[0], x[2]))

    seen_products: set[str] = set()

    def take(rows, chosen, per_photo, allow_used):
        for s, ok, iid, img, pkey in rows:
            if len(chosen) >= max_n:
                break
            if iid in chosen or (not allow_used and iid in used_ids):
                continue
            if img is not None and per_photo.get(img, 0) >= PER_PHOTO:
                continue
            if pkey and pkey in seen_products:
                continue
            chosen.append(iid)
            if pkey:
                seen_products.add(pkey)
            if img is not None:
                per_photo[img] = per_photo.get(img, 0) + 1

    chosen: list[int] = []
    per_photo: dict = {}
    ev_rows = []
    for iid in evidence:
        c = by_id.get(iid)
        if c and _crop_area(c["item"]) <= MAX_CROP_AREA:
            ev_rows.append((99.0, True, iid, getattr(c.get("image"), "id", None) or getattr(c["item"], "image_id", None),
                            _product_key(c["item"], c.get("image"))))
    take(ev_rows, chosen, per_photo, allow_used=True)
    take([r for r in scored if r[1]], chosen, per_photo, allow_used=False)
    # No top-up with non-qualifying items (2026-12-29): every trend type now
    # has a real test, and topping up from the cited items brought back
    # unrelated photos (on a re-pick, the trend's old random ones).
    # Nothing qualified: show no photos rather than unrelated ones. (A
    # fallback to the cited items used to bring back the old random picks -
    # on a re-pick those are the trend's current photos.)
    return chosen


# ── Vision check (2026-12-30) ────────────────────────────────────────────────
# Word rules shortlist; Claude looks at the crops and keeps only those that
# show the trend. Run once when photos are chosen (a run, or a re-pick) and
# saved: viewing an analysis never calls it.

SHORTLIST = 16          # crops sent to the vision check per trend
VISION_CONCURRENCY = 6  # trends checked at once
CHECK_PROMPT = """You are checking the example photos for an in-store retail trend.

TREND: {name} ({category})
{description}

Below are {n} numbered photos of single products cropped from shelf photos. A photo belongs to this trend only if the product in it clearly shows the trend's defining signal - the specific material, pattern, motif, colour story, occasion or product form the trend is about. A similar colour, the same product category or a generic holiday look is not enough (for "City-illustrated holiday ceramics", a ceramic mug with a city or building illustration qualifies; a plain red-and-white holiday canister does not).

Return ONLY JSON: {{"show": [the numbers of the photos that clearly show the trend]}}"""


def _crop_b64(c: dict) -> Optional[str]:
    """A candidate's product picture as a small JPEG, base64: the saved crop,
    or cut from the shelf photo (see instore_crops). None if neither is here."""
    import base64
    from analysis.instore_crops import product_jpeg
    it, img = c["item"], c.get("image")
    data = product_jpeg(getattr(it, "cropped_file_path", None), getattr(img, "file_path", None),
                        getattr(img, "file_type", None), getattr(it, "bbox", None), max_side=448, quality=80)
    return base64.b64encode(data).decode() if data else None


async def verify_examples(trend: dict, shortlist: list[int], items_by_id: dict, *,
                          ref_id: Optional[int] = None, info: Optional[dict] = None) -> list[int]:
    """The shortlisted item ids whose crop Claude confirms shows the trend,
    in shortlist order. Crops that can't be read are dropped. If the check
    itself fails, the shortlist is kept (a word-matched photo beats none
    after a transient API error)."""
    import asyncio
    from analysis.claude_raw import messages_create, parse_json, response_text
    from config import settings
    if not shortlist:
        return []
    ids = [iid for iid in shortlist if iid in items_by_id]
    imgs = await asyncio.gather(*[asyncio.to_thread(_crop_b64, items_by_id[iid]) for iid in ids])
    numbered = [(iid, b) for iid, b in zip(ids, imgs) if b]
    if info is not None:
        info["checked"] = info.get("checked", 0) + len(numbered)
    if not numbered:
        # No picture readable on this machine: keep the word-matched
        # shortlist rather than wipe the trend's photos. (2026-12-30: the API
        # can't see the worker's crop files, and the first version of this
        # check emptied every trend on a re-pick.)
        log.warning("instore_example_check_no_images", trend=trend.get("name"), shortlist=len(ids))
        if info is not None:
            info["unchecked"] = True
        return ids[:MAX_EXAMPLES]
    content: list[dict] = [{"type": "text", "text": CHECK_PROMPT.format(
        name=trend.get("name", ""), category=trend.get("category", ""),
        description=(trend.get("description") or "")[:800], n=len(numbered))}]
    for n, (_, b) in enumerate(numbered, 1):
        content.append({"type": "text", "text": f"Photo {n}:"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b}})
    body = {"model": settings.aldi_recommend_fast_model, "max_tokens": 16000,
            "messages": [{"role": "user", "content": content}]}
    try:
        data = await messages_create(body, feature="instore_example_check", ref_type="instore_trend", ref_id=ref_id)
        raw = parse_json(response_text(data))
        show = raw.get("show") if isinstance(raw, dict) else raw
        keep = set()
        for v in show or []:
            try:
                keep.add(int(str(v).strip("[] ")))
            except (TypeError, ValueError):
                continue
    except Exception as exc:  # noqa: BLE001
        log.warning("instore_example_check_failed", trend=trend.get("name"), error=str(exc)[:200])
        if info is not None:
            info["unchecked"] = True
        return [iid for iid, _ in numbered][:MAX_EXAMPLES]
    return [iid for n, (iid, _) in enumerate(numbered, 1) if n in keep][:MAX_EXAMPLES]


async def choose_examples_many(jobs: list[dict], items_by_id: dict,
                               used: Optional[set[int]] = None) -> list[tuple[list[int], dict]]:
    """Examples for several trends of one Set: [(item ids, info)] per job.
    Hero items are shortlisted in order (so two trends don't share crops)
    and checked in parallel; a trend left with nothing then tries main
    items the same way (2026-12-30). `info` records what happened, for the
    card's "why no photo" line: hero / main shortlist sizes, photos the AI
    checked, the tier the photos came from.
    Each job: {trend, supporting, evidence, ref_id}."""
    import asyncio
    used = set(used or set())
    candidates = list(items_by_id.values())
    sem = asyncio.Semaphore(VISION_CONCURRENCY)
    infos = [{"hero": 0, "main": 0, "checked": 0, "tier": None} for _ in jobs]

    def shortlist(tier: str, which: list[int]) -> dict[int, list[int]]:
        out = {}
        for k in which:
            j = jobs[k]
            sl = select_examples(j["trend"], candidates, j.get("supporting") or set(), used, max_n=SHORTLIST,
                                 evidence_ids=(j.get("evidence") or []) if tier == "hero" else [], prominence=tier)
            used.update(sl)
            infos[k][tier] = len(sl)
            out[k] = sl
        return out

    async def check(k: int, sl: list[int]) -> list[int]:
        async with sem:
            return await verify_examples(jobs[k]["trend"], sl, items_by_id, ref_id=jobs[k].get("ref_id"), info=infos[k])

    results: dict[int, list[int]] = {}
    hero = shortlist("hero", list(range(len(jobs))))
    for k, kept in zip(hero, await asyncio.gather(*[check(k, sl) for k, sl in hero.items()])):
        results[k] = kept
        if kept:
            infos[k]["tier"] = "hero"
    # Hero photos rejected or none matched: try main items, still AI-checked.
    empty = [k for k in range(len(jobs)) if not results.get(k)]
    if empty:
        used.difference_update(i for k in empty for i in hero.get(k, []))
        main = shortlist("main", empty)
        for k, kept in zip(main, await asyncio.gather(*[check(k, sl) for k, sl in main.items()])):
            results[k] = kept
            if kept:
                infos[k]["tier"] = "main"
    return [(results.get(k, []), infos[k]) for k in range(len(jobs))]


# ── Re-pick for analyses that already ran ────────────────────────────────────

def _trend_dict(t) -> dict:
    return {"name": t.name, "category": t.category, "description": t.description or "", "dominant_colours": t.dominant_colours or [],
            "dominant_materials": t.dominant_materials or [], "dominant_patterns": t.dominant_patterns or [],
            "dominant_styles": t.dominant_styles or [], "dominant_taxonomy": t.dominant_taxonomy or []}


async def _scope_items(db: AsyncSession, t) -> list[dict]:
    """The analysable items a trend's Set was run over (same predicates as
    the engine's _load_items), without the heavy embedding column."""
    from analysis.instore_trend_engine import _month_range
    from database.models import InStoreCatalogueImage, InStoreCatalogueItem
    if t.period_month:
        lo, hi = _month_range(None, month=t.period_month)
    else:
        lo, hi = _month_range(t.months_window, now=t.created_at or datetime.utcnow())
    stmt = (select(InStoreCatalogueItem, InStoreCatalogueImage)
            .join(InStoreCatalogueImage, InStoreCatalogueItem.image_id == InStoreCatalogueImage.id)
            .options(load_only(InStoreCatalogueItem.id, InStoreCatalogueItem.image_id, InStoreCatalogueItem.product_name,
                               InStoreCatalogueItem.category, InStoreCatalogueItem.subcategory,
                               InStoreCatalogueItem.product_segment, InStoreCatalogueItem.prominence,
                               InStoreCatalogueItem.colours, InStoreCatalogueItem.materials,
                               InStoreCatalogueItem.patterns, InStoreCatalogueItem.style_tags,
                               InStoreCatalogueItem.bbox, InStoreCatalogueItem.cropped_file_path),
                     load_only(InStoreCatalogueImage.id, InStoreCatalogueImage.retailer,
                               InStoreCatalogueImage.file_path, InStoreCatalogueImage.file_type))
            .where(and_(InStoreCatalogueItem.embedding.isnot(None),
                        InStoreCatalogueItem.prominence.in_(["hero", "main"]))))
    if lo is not None:
        stmt = stmt.where(InStoreCatalogueImage.created_at >= lo)
    if hi is not None:
        stmt = stmt.where(InStoreCatalogueImage.created_at < hi)
    if t.country:
        stmt = stmt.where(InStoreCatalogueImage.country == t.country)
    if t.retailer:
        stmt = stmt.where(InStoreCatalogueImage.retailer == t.retailer)
    return [{"item": it, "image": img} for it, img in (await db.execute(stmt)).all()]


async def reselect_examples(db: AsyncSession, trends: list) -> dict:
    """Re-pick example photos for trends that already ran. Cluster
    membership is not stored, so the trend's current examples stand in for
    its supporting items. Trends of one Set share the used-photo set, as in
    a run, so two trends of a Set don't show the same crops."""
    from database.models import InStoreTrendExample
    changed = 0
    by_set: dict[tuple, list] = {}
    for t in trends:
        by_set.setdefault((t.week_start, t.generation), []).append(t)
    for _, set_trends in by_set.items():
        items = await _scope_items(db, set_trends[0])
        if not items:
            continue
        ordered = sorted(set_trends, key=lambda x: -(x.item_count or 0))
        jobs = []
        for t in ordered:
            old = set((await db.execute(select(InStoreTrendExample.item_id)
                                        .where(InStoreTrendExample.trend_id == t.id))).scalars().all())
            jobs.append({"trend": _trend_dict(t), "supporting": old, "ref_id": t.id,
                         "evidence": list(getattr(t, "evidence_item_ids", None) or [])})
        results = await choose_examples_many(jobs, {c["item"].id: c for c in items})
        for t, (chosen, info) in zip(ordered, results):
            t.example_check = info
            # Always replace: a trend with no matching photo loses its old
            # (unrelated) ones instead of keeping them.
            await db.execute(delete(InStoreTrendExample).where(InStoreTrendExample.trend_id == t.id))
            for i, iid in enumerate(chosen):
                db.add(InStoreTrendExample(trend_id=t.id, item_id=iid, relevance_score=1.0 - i * 0.05,
                                           is_hero=(i == 0)))
            changed += 1
        await db.commit()
    log.info("instore_examples_reselected", trends=len(trends), changed=changed)
    return {"trends": len(trends), "changed": changed}
