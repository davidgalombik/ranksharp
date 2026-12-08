"""In-store White Space discovery: steps 1 and 2 (2026-11-29).

Spec: "White Space Discovery – Build Spec for In-store Trends". Each month
has three Category Captain reports. For each one:

  1. ALDI range  — the range slide (or product images) is read into an
                   editable table: name, type, material, colour, pattern,
                   theme, and where the product sits on the image.
  2. Coverage    — every in-store theme from the month's analysis is checked
                   against that table: covered, thin, gap, or no fit for the
                   category; gaps get search ideas the team can edit before
                   approving them.

Step 3 (white-space search) reuses the Aldi Trends recommender later.
"""
from __future__ import annotations

import asyncio
import base64
import io
from typing import Any, Optional

import structlog

from analysis.claude_raw import messages_create, parse_json, response_text
from config import settings

log = structlog.get_logger()

MAX_TOKENS = 16000   # current models think by default; leave room for the answer

# Product types per category decide which themes fit a report. A starting
# list to confirm with the team (spec open question "Category product lists").
CATEGORIES: dict[str, dict[str, Any]] = {
    "home_storage": {
        "label": "Home Storage",
        "product_types": [
            "baskets", "storage bins", "storage boxes", "lidded boxes", "canisters", "jars", "trinket trays",
            "trays", "jewellery storage", "vanity organisers", "drawer organisers", "caddies", "magazine files",
            "laundry baskets and bags", "storage ottomans", "rolling carts", "shelf organisers", "hooks and racks",
            "kids' storage", "toy storage",
        ],
    },
    "tabletop_candle": {
        "label": "Tabletop & Candle",
        "product_types": [
            "placemats", "coasters", "napkins", "napkin rings", "table runners", "tablecloths", "chargers",
            "dinnerware", "serveware", "platters", "bowls", "glassware", "drinkware", "candles", "candle holders",
            "tealight holders", "candle jars", "wax melts", "reed diffusers", "vases", "tiered trays",
        ],
    },
    "food_storage": {
        "label": "Food Storage",
        "product_types": [
            "food storage containers", "canisters", "jars", "spice jars", "spice racks", "bread bins",
            "lunch boxes", "lunch bags", "bento boxes", "drink bottles", "produce keepers", "pantry organisers",
            "storage baskets for pantry", "cookie jars", "butter dishes", "food covers", "picnic storage",
        ],
    },
}

RESULTS = ("covered", "thin", "gap", "no_fit")
GAP_KINDS = ("missing_theme", "trend_on_existing", "thin_season")


# ── Step 1: read the range ───────────────────────────────────────────────────

EXTRACT_PROMPT = """This image is part of ALDI's monthly {category} range for a Category Captain report: a range slide (a collage of products) or individual product photos.

List every distinct ALDI product shown. A set sold together (e.g. "jewellery box + stacking trays") is one product; colourways of one product are one product with all colours listed. Ignore logos, titles, prices, decoration and background props.

For each product give:
- name: a short buyer-style name, e.g. "Bow-lid jar", "Ghost and pumpkin baskets"
- type: the product type, e.g. canister, basket, bin, rolling cart, placemat, candle
- material: main material(s), e.g. "glass, gold lid", "water hyacinth", "crochet rope"
- colour: main colour(s)
- pattern: pattern or motif, or "Plain"
- theme: the look or occasion it belongs to, e.g. Halloween, vanity, natural woven, floral cottage, organisation
- bbox: where the product sits on this image as [x, y, width, height], each 0–1 from the top-left

Return ONLY JSON: {{"products": [{{"name": "...", "type": "...", "material": "...", "colour": "...", "pattern": "...", "theme": "...", "bbox": [0.1, 0.2, 0.3, 0.3]}}]}}
If no products are visible, return {{"products": []}}."""


def _image_block(jpeg: bytes) -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.standard_b64encode(jpeg).decode("utf-8")}}


def _clean(v: Any, cap: int = 120) -> str:
    return " ".join(str(v or "").split())[:cap]


def _bbox(v: Any) -> Optional[list[float]]:
    try:
        x, y, w, h = (float(n) for n in v)
    except Exception:  # noqa: BLE001
        return None
    x, y = min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)
    w, h = min(max(w, 0.0), 1.0 - x), min(max(h, 0.0), 1.0 - y)
    return [round(x, 4), round(y, 4), round(w, 4), round(h, 4)] if w > 0.01 and h > 0.01 else None


async def extract_range(jpeg: bytes, category: str, *, ref_id: Optional[int] = None) -> list[dict]:
    """Products on one range image → [{name, type, material, colour, pattern, theme, bbox}]."""
    label = CATEGORIES.get(category, {}).get("label", category)
    body = {"model": settings.aldi_recommend_fast_model, "max_tokens": MAX_TOKENS,
            "messages": [{"role": "user", "content": [_image_block(jpeg),
                                                      {"type": "text", "text": EXTRACT_PROMPT.format(category=label)}]}]}
    for attempt in (1, 2):
        data = await messages_create(body, feature="ws_range_extract", ref_type="ws_report", ref_id=ref_id)
        try:
            raw = parse_json(response_text(data))
        except ValueError as exc:
            log.warning("ws_extract_unparseable", report_id=ref_id, attempt=attempt, stop_reason=data.get("stop_reason"),
                        error=str(exc))
            continue
        products = raw.get("products") if isinstance(raw, dict) else raw
        if isinstance(products, list):
            out = []
            for p in products:
                if not isinstance(p, dict) or not _clean(p.get("name")):
                    continue
                out.append({"name": _clean(p.get("name"), 200), "type": _clean(p.get("type")),
                            "material": _clean(p.get("material")), "colour": _clean(p.get("colour")),
                            "pattern": _clean(p.get("pattern")) or "Plain", "theme": _clean(p.get("theme")),
                            "bbox": _bbox(p.get("bbox"))})
            return out
    raise RuntimeError("Could not read the products from this image after two attempts.")


def file_to_pages(data: bytes, filename: str, max_pages: int = 6) -> list[bytes]:
    """An uploaded file → JPEG pages (images: one; PDFs: up to `max_pages`)."""
    from analysis.catalogue_payload import encode_jpeg, prepare_vision_payload
    ext = (filename.rsplit(".", 1)[-1] if "." in filename else "").lower()
    if ext == "pdf":
        from pdf2image import convert_from_bytes
        pages = convert_from_bytes(data, first_page=1, last_page=max_pages, dpi=150)
        out = []
        for img in pages:
            img.thumbnail((2000, 2000))
            out.append(encode_jpeg(img.convert("RGB"), quality=85, optimize=True))
        return out
    jpg, kind = prepare_vision_payload(data, ext or "png")
    if kind != "jpeg":
        from PIL import Image
        img = Image.open(io.BytesIO(data))
        img.thumbnail((2000, 2000))
        jpg = encode_jpeg(img.convert("RGB"), quality=85, optimize=True)
    return [jpg]


# ── Step 2: coverage check ───────────────────────────────────────────────────

COVERAGE_PROMPT = """You are a senior buyer for ALDI US preparing the {category} Category Captain report for {month_label}. White space is mostly NEW VERSIONS of products ALDI already sells (a new pattern, colour, material, finish or form), and only occasionally a new product type.

ALDI {category} RANGE THIS MONTH
{range_block}

PRODUCT TYPES THAT BELONG TO {category_upper}
{types}

IN-STORE THEMES FROM THIS MONTH'S STORE WALKS (the market)
{themes_block}

For EACH in-store theme above, judge it against the ALDI range:
- "covered": ALDI already carries this look on suitable products.
- "thin": ALDI has it, but too few products for how strong the theme is in store (a thin season).
- "gap": ALDI has nothing in this look for {category}.
- "no_fit": no {category} product type could carry this theme; it is not white space for this report.

For "thin" and "gap" also give:
- gap_kind: "missing_theme" (the look is absent from the range), "trend_on_existing" (ALDI sells the product but not in this trend, e.g. baskets but nothing beaded), or "thin_season" (too few products for the theme).
- search_ideas: 2–4 short product searches that apply the theme to {category} product types, ideally as variations of ALDI's own products (e.g. "beaded Halloween trinket trays", "leopard print storage boxes").

Return ONLY JSON:
{{"themes": [{{"trend_id": <id from the list>, "theme": "<theme name>", "result": "covered|thin|gap|no_fit", "aldi_match": "<the ALDI products that carry it, or 'None'>", "aldi_products": [<the [numbers] of those ALDI products, [] if none>], "gap_kind": "missing_theme|trend_on_existing|thin_season|", "search_ideas": ["..."], "reason": "<under 20 words>"}}]}}
Include every theme exactly once."""


def _range_block(items: list[dict]) -> str:
    if not items:
        return "(no products)"
    # Numbered so the check can say which products carry a theme; the page
    # shows their pictures (2026-12-07).
    return "\n".join(f"[{n}] {i['name']} | type: {i['type']} | material: {i['material']} | colour: {i['colour']} | "
                      f"pattern: {i['pattern']} | theme: {i['theme']}" for n, i in enumerate(items, 1))


def _themes_block(trends: list[dict]) -> str:
    lines = []
    for t in trends:
        bits = [f"[{t['id']}] {t['name']} ({t.get('category') or 'theme'}"
                + (f", {t['momentum']}" if t.get("momentum") else "") + f", {t.get('item_count', 0)} items)"]
        if t.get("description"):
            bits.append(f"    {t['description'][:300]}")
        attrs = []
        for key in ("dominant_colours", "dominant_materials", "dominant_patterns", "dominant_styles"):
            vals = t.get(key) or []
            if vals:
                attrs.append(f"{key.replace('dominant_', '')}: {', '.join(map(str, vals[:6]))}")
        if attrs:
            bits.append("    " + " | ".join(attrs))
        lines.append("\n".join(bits))
    return "\n".join(lines)


COVERAGE_BATCH = 40   # themes per coverage call; a combined month can have 100+


async def coverage_check(category: str, month_label: str, items: list[dict], trends: list[dict],
                         *, ref_id: Optional[int] = None) -> list[dict]:
    """One row per in-store theme: result, ALDI match, gap kind, search ideas,
    on/off. Large theme lists are checked in parallel batches so the answer
    always fits (2026-12-08, combined retailer analyses)."""
    if len(trends) <= COVERAGE_BATCH:
        return await _coverage_batch(category, month_label, items, trends, ref_id=ref_id)
    chunks = [trends[i:i + COVERAGE_BATCH] for i in range(0, len(trends), COVERAGE_BATCH)]
    parts = await asyncio.gather(*[_coverage_batch(category, month_label, items, c, ref_id=ref_id) for c in chunks])
    rows = [r for part in parts for r in part]
    order = {"thin": 0, "gap": 1, "covered": 2, "no_fit": 3}
    rows.sort(key=lambda x: (order.get(x["result"], 9), -int(x.get("item_count") or 0)))
    return rows


async def _coverage_batch(category: str, month_label: str, items: list[dict], trends: list[dict],
                          *, ref_id: Optional[int] = None) -> list[dict]:
    cfg = CATEGORIES[category]
    prompt = COVERAGE_PROMPT.format(
        category=cfg["label"], category_upper=cfg["label"].upper(), month_label=month_label,
        range_block=_range_block(items), types=", ".join(cfg["product_types"]), themes_block=_themes_block(trends),
    )
    body = {"model": settings.aldi_recommend_model, "max_tokens": MAX_TOKENS,
            "messages": [{"role": "user", "content": prompt}]}
    raw = None
    for attempt in (1, 2):
        data = await messages_create(body, feature="ws_coverage", ref_type="ws_report", ref_id=ref_id)
        try:
            raw = parse_json(response_text(data))
        except ValueError as exc:
            log.warning("ws_coverage_unparseable", report_id=ref_id, attempt=attempt,
                        stop_reason=data.get("stop_reason"), error=str(exc))
            raw = None
            continue
        if isinstance(raw, dict):
            raw = raw.get("themes")
        if isinstance(raw, list) and raw:
            break
    if not isinstance(raw, list) or not raw:
        raise RuntimeError("The coverage check did not return any themes after two attempts.")

    by_id = {t["id"]: t for t in trends}
    rows, seen = [], set()
    for r in raw:
        if not isinstance(r, dict):
            continue
        try:
            tid = int(r.get("trend_id"))
        except (TypeError, ValueError):
            tid = None
        t = by_id.get(tid)
        if t is None or tid in seen:
            continue
        seen.add(tid)
        result = str(r.get("result") or "").lower().strip()
        result = result if result in RESULTS else "gap"
        kind = str(r.get("gap_kind") or "").lower().strip()
        kind = kind if kind in GAP_KINDS and result in ("thin", "gap") else ("thin_season" if result == "thin" else "")
        ideas = [_clean(s, 80) for s in (r.get("search_ideas") or []) if _clean(s)][:4] if result in ("thin", "gap") else []
        nums = []
        for v in r.get("aldi_products") or []:
            try:
                n = int(str(v).strip("[] "))
            except (TypeError, ValueError):
                continue
            if 1 <= n <= len(items) and items[n - 1].get("id") is not None and items[n - 1]["id"] not in nums:
                nums.append(items[n - 1]["id"])
        rows.append({"trend_id": tid, "theme": t["name"], "theme_type": t.get("category"),
                     "item_count": t.get("item_count", 0), "result": result,
                     "aldi_match": _clean(r.get("aldi_match"), 200) or "None", "gap_kind": kind,
                     "aldi_item_ids": nums[:8],
                     "search_ideas": ideas, "reason": _clean(r.get("reason"), 200),
                     "on": result in ("thin", "gap")})
    # A theme the model skipped still shows, for the team to judge.
    for t in trends:
        if t["id"] not in seen:
            rows.append({"trend_id": t["id"], "theme": t["name"], "theme_type": t.get("category"),
                         "item_count": t.get("item_count", 0), "result": "gap", "aldi_match": "Not checked",
                         "gap_kind": "", "search_ideas": [], "reason": "Not judged by the check; review it.",
                         "on": False})
    order = {"thin": 0, "gap": 1, "covered": 2, "no_fit": 3}
    rows.sort(key=lambda x: (order.get(x["result"], 9), -int(x.get("item_count") or 0)))
    return rows


# ── Combined retailer analyses (2026-12-08) ──────────────────────────────────
# In-store Trends is run one retailer at a time. For White Space the month's
# retailer analyses are read together: themes that describe the same look at
# different stores are merged into one market theme, and its strength is how
# many retailers showed it.

MERGE_PROMPT = """You are a senior trend analyst for ALDI US. Below are the in-store themes found at {n_retailers} US retailers in {month_label}, one store walk analysed per retailer. Different stores name the same look differently.

Group them into MARKET THEMES: put themes in the same group only when they describe the same look (same material, pattern, colour story, style or season idea), even if worded differently. Do not merge looks that merely share a word. A theme seen at only one retailer is its own group.

THEMES (one per line: [id] retailer: theme (type, momentum, items) - description)
{themes_block}

For each market theme give:
- name: a short buyer-friendly name (under 8 words)
- category: material | pattern | colour | style | season | product_form | theme
- description: one sentence describing the look across the stores
- members: the [ids] of every theme in it

Every id must appear in exactly one market theme.
Return ONLY JSON: {{"themes": [{{"name": "...", "category": "...", "description": "...", "members": [12, 40]}}]}}"""


def _merge_block(trends: list[dict]) -> str:
    lines = []
    for t in trends:
        attrs = []
        for key in ("dominant_colours", "dominant_materials", "dominant_patterns", "dominant_styles"):
            vals = t.get(key) or []
            if vals:
                attrs.append(", ".join(map(str, vals[:4])))
        desc = _clean(t.get("description"), 160)
        lines.append(f"[{t['id']}] {t.get('retailer') or '?'}: {t['name']} ({t.get('category') or 'theme'}"
                     + (f", {t['momentum']}" if t.get("momentum") else "") + f", {t.get('item_count', 0)} items)"
                     + (f" - {desc}" if desc else "") + (f" | {'; '.join(attrs)}" if attrs else ""))
    return "\n".join(lines)


async def merge_retailer_themes(trends: list[dict], month_label: str, *, ref_id: Optional[int] = None) -> list[dict]:
    """Retailer themes → market themes: [{name, category, description, members: [trend ids]}].
    Every input theme lands in exactly one market theme; any the model
    leaves out become their own."""
    by_id = {t["id"]: t for t in trends}
    prompt = MERGE_PROMPT.format(n_retailers=len({t.get("retailer") for t in trends}), month_label=month_label,
                                 themes_block=_merge_block(trends))
    body = {"model": settings.aldi_recommend_model, "max_tokens": MAX_TOKENS,
            "messages": [{"role": "user", "content": prompt}]}
    raw = None
    for attempt in (1, 2):
        data = await messages_create(body, feature="ws_merge_themes", ref_type="ws_report", ref_id=ref_id)
        try:
            raw = parse_json(response_text(data))
        except ValueError as exc:
            log.warning("ws_merge_unparseable", attempt=attempt, stop_reason=data.get("stop_reason"), error=str(exc))
            raw = None
            continue
        if isinstance(raw, dict):
            raw = raw.get("themes")
        if isinstance(raw, list) and raw:
            break
    if not isinstance(raw, list) or not raw:
        raise RuntimeError("Could not combine the retailer analyses after two attempts.")
    groups, used = [], set()
    for g in raw:
        if not isinstance(g, dict):
            continue
        members = []
        for v in g.get("members") or []:
            try:
                i = int(str(v).strip("[] "))
            except (TypeError, ValueError):
                continue
            if i in by_id and i not in used:
                used.add(i)
                members.append(i)
        if not members:
            continue
        first = by_id[members[0]]
        groups.append({"name": _clean(g.get("name"), 120) or first["name"],
                       "category": _clean(g.get("category"), 40) or first.get("category") or "theme",
                       "description": _clean(g.get("description"), 400) or first.get("description") or "",
                       "members": members})
    for t in trends:
        if t["id"] not in used:
            groups.append({"name": t["name"], "category": t.get("category") or "theme",
                           "description": t.get("description") or "", "members": [t["id"]]})
    return groups
