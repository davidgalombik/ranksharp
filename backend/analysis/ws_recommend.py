"""In-store White Space, step 3: find white-space products (2026-11-30).

For every theme approved in step 2, search the web for up to 5 products a
team could develop for ALDI's range: mostly NEW VERSIONS of products ALDI
already sells (new pattern, colour, material, finish or form), occasionally
a new product type that fits the category.

Reuses the ALDI Trends recommender stages (plan, discover, rank, verify,
select, rule check, repair, thumbnails, no repeats) with white-space prompts:
analysis/aldi_recommender.py runs them when `ctx.kind == "whitespace"`.
"""
from __future__ import annotations

import base64
import io
from typing import Any, Callable, Optional

import structlog

from analysis import aldi_recommender as rec
from analysis.claude_raw import messages_create, parse_json, response_text
from analysis.whitespace import CATEGORIES, MAX_TOKENS
from config import settings

log = structlog.get_logger()

PICKS = 5

# Teams per category report: Sapana and Adrah split by material; Tabletop &
# Candle also has a Fragrance tab so candles have a home.
WS_TEAMS: dict[str, list[str]] = {
    "home_storage": ["sapana", "adrah"],
    "tabletop_candle": ["sapana", "adrah", "fragrance"],
    "food_storage": ["sapana", "adrah"],
}

FRAGRANCE_SCOPE = ("Only select candles and home fragrance products: jar, pillar, taper, votive and tea-light candles, "
                   "wax melts, reed diffusers, room and linen sprays. Exclude everything else.")

# ── Prompts (<<CAT>> / <<TYPES>> are filled per category) ────────────────────

ROLE = ("You are a senior buyer and product developer for ALDI US, responsible for the <<CAT>> Category Captain report. "
        "You find white space: looks that are strong in stores but missing from ALDI's range, expressed as new versions of "
        "products ALDI already sells. You know materials, finishes, price architecture and what sells at US mass and "
        "mid-market retail.")

CRITERIA = """Product criteria (all must be met)
* In scope: a <<CAT>> product, i.e. one of these product types: <<TYPES>>.
* Theme fit: it clearly expresses the in-store theme through its colour, pattern, motif, material, finish or form.
* A variation first: prefer a product that is a new version of something in ALDI's range (the same kind of product with a new pattern, colour, material, finish or form). A new product type is allowed only as the exception, and only if it fits <<CAT>>.
* Sellable at ALDI: looks good on shelf and could be made at volume; no one-off artisan pieces.
* Proven demand: prefer products carrying a label such as Best Seller, Top Rated or Popular Pick, or rated 4.3 stars or higher with at least 100 reviews, or another visible popularity signal. Do not exclude a product from a retailer that doesn't label or rate for lacking a label.
* Current: in stock and currently listed. Only products whose page was actually opened and verified can be chosen.
* Price: US${price_min:.0f}–{price_max:.0f} retail. For non-US retailers apply the band to the USD equivalent.
* No licensed characters or branded IP.
Retailers: choose the best and most relevant products wherever they are sold. When two are comparably strong, prefer the one from a preferred retailer (any tier other than "other"). Use no more than 3 products from any one retailer."""

PLAN = """{role}

TASK: write web search queries that find white-space products for ALDI's <<CAT>> range: products that express the in-store theme below and that ALDI does not sell yet. Mostly NEW VERSIONS of ALDI's existing <<CAT>> products (a new pattern, colour, material, finish or form); occasionally a new product type that fits <<CAT>>. {material_scope}

The products must be <<CAT>> product types: <<TYPES>>.

THEME AND CONTEXT
{digest_block}

PREFERRED RETAILERS (search these by name first, e.g. "Target leopard print storage box")
{retailer_block}

{avoid_block}{feedback_block}{hints_block}{rotation_block}RULES
- Return exactly {n} queries as a JSON array: [{{"query": "...", "theme_id": "T1", "tier": "mass_value|marketplace|mid_market|premium|brand|open", "material": "..."}}]
- Start from the team's search ideas, then cross ALDI's range products with the theme's colours, patterns, materials and forms (e.g. ALDI's ghost basket x beaded = "beaded Halloween trinket tray").
- Search the preferred retailers first, then the whole web: about two thirds of the queries name a retailer from the list, picked for being likely to sell this product type in this look; the rest are open-web ("tier": "open"). There is no quota by tier.
- Each query names a concrete product type plus the theme attribute, 3–10 words.
- Do not target amazon.com{amazon_note}.
- No two queries may be near-duplicates, and none may repeat a query listed under AVOID.
Return ONLY the JSON array."""

SELECT_RULE = ('* Say what changed: the ALDI range product it is a version of (named exactly as in the range list) and the '
               'dimension that changed. If it is not a version of any ALDI product, set variation_of to "" and changed to '
               '"new product type".')

PICK_EXTRA = (',\n      "variation_of": "<ALDI range product name, or \'\'>",\n'
              '      "changed": "pattern" | "colour" | "material" | "finish" | "form" | "new product type",\n'
              '      "change_note": "<under 10 words, e.g. material: crochet rope to beaded>"')


def ws_text(category: str) -> dict:
    """The recommender's text set for one category's white-space search."""
    cfg = CATEGORIES[category]
    fill = lambda s: s.replace("<<CAT>>", cfg["label"]).replace("<<TYPES>>", ", ".join(cfg["product_types"]))  # noqa: E731
    discover = rec.DISCOVER_PROMPT
    for a, b in (("for a home storage or organisation item", f"for a {cfg['label']} product ({', '.join(cfg['product_types'][:10])}, …)"),
                 ("Skip furniture units, carts, purely decorative items, and anything with licensed characters.",
                  "Skip category or listing pages, furniture, and anything with licensed characters.")):
        assert a in discover, a
        discover = discover.replace(a, b)
    verify = rec.VERIFY_PROMPT.replace(
        '  "licensed_ip": true/false,\n',
        '  "licensed_ip": true/false,\n  "product_type": "<what it is, e.g. basket, placemat, canister, candle>",\n'
        '  "is_candle_or_fragrance": true/false,\n')
    assert verify != rec.VERIFY_PROMPT
    return {
        "role": fill(ROLE), "criteria": fill(CRITERIA), "plan": fill(PLAN), "discover": discover, "verify": verify,
        "select_rule": SELECT_RULE, "pick_extra": PICK_EXTRA,
        "family_enum": '"fabric" | "metal" | "ceramic" | "glass" | "wood" | "plastic" | "candles"',
        "rank_focus": fill("fit to the theme (colour, pattern, material, form), likelihood of being a <<CAT>> product that "
                           "varies an ALDI range product, looks sellable at mass retail"),
        "hints_example": "name the product type and the theme attribute, target the price band, prefer retailers that show ratings",
        "distill_scope": fill("finds <<CAT>> white-space products on the web"),
    }


def build_context(*, run_id: int, category: str, team: str, theme: dict, trend: dict, items: list[dict],
                  trend_bible: Optional[str], prefs: dict, retailers: list[dict], shown: list[dict],
                  feedback: list[dict], rejected: list[dict], previous_queries: list[str]) -> rec.RunContext:
    """A recommender context for one approved theme, one team."""
    label = CATEGORIES[category]["label"]
    desc = [trend.get("description") or ""]
    if theme.get("reason"):
        desc.append(f"Why it is white space: {theme['reason']}")
    desc.append(f"In ALDI's range today: {theme.get('aldi_match') or 'None'}.")
    if theme.get("search_ideas"):
        desc.append("The team's search ideas: " + "; ".join(theme["search_ideas"]))
    range_lines = "; ".join(f"{i['name']} ({i['type']}, {i['material']}, {i['colour']}, {i['pattern']})" for i in items[:40])
    notes = f"ALDI's {label} range this month: {range_lines or 'not given'}."
    if trend_bible:
        notes += f"\nTrend Bible directions for the season: {trend_bible[:1500]}"
    digest = {"themes": [{"id": "T1", "name": theme["theme"], "description": " ".join(d for d in desc if d),
                          "colours": trend.get("dominant_colours") or [], "materials": trend.get("dominant_materials") or [],
                          "product_types": [], "element_refs": [], "pages": []}],
              "pages": [], "notes": notes}
    ctx = rec.RunContext(run_id=run_id, session_id=0, team=team, digest=digest, prefs=prefs, retailers=retailers,
                         shown=shown, feedback=feedback, previous_queries=previous_queries, rejected=rejected)
    ctx.kind = "whitespace"
    ctx.text = ws_text(category)
    ctx.ref_type = "ws_run"
    ctx.ws_fragrance_tab = "fragrance" in WS_TEAMS.get(category, [])
    cfg = dict(ctx.team_cfg)
    if team == "fragrance":
        cfg["material_block"], cfg["families"] = FRAGRANCE_SCOPE, ["candles"]
    ctx.team_cfg = cfg
    return ctx


def _clip(v: Any, cap: int) -> Optional[str]:
    s = " ".join(str(v or "").split())[:cap]
    return s or None


async def search_theme(ctx: rec.RunContext, on_stage: Callable[[str, dict], None]) -> dict:
    """Plan → search → rank → open pages → choose 5 → rule check → one repair.
    Returns {"queries", "picks", "near_misses", "stats"}; picks and near
    misses carry the candidate (url, domain, facts, og_image) and the
    selector's fields."""
    queries = await rec.plan_queries(ctx, settings.ws_queries_per_theme)
    if not queries:
        raise RuntimeError("query planning returned nothing")
    on_stage("searching", {"queries": len(queries)})
    done = {"n": 0, "found": 0}

    def query_done(q, picked):
        done["n"] += 1
        done["found"] += len(picked)
        on_stage("searching", {"queries": len(queries), "queries_done": done["n"], "found": done["found"]})

    found = await rec.discover(ctx, queries, on_query_done=query_done)
    cands = []
    for i, c in enumerate(found, 1):
        if ctx.seen.match(c["url"], c.get("title")):
            continue
        cands.append({**c, "id": i})
    to_verify = await rec.rank(ctx, cands, settings.ws_verify_per_theme)
    on_stage("checking", {"found": len(found), "to_verify": len(to_verify), "checked": 0})
    checked = {"n": 0}

    def page_done(c, r):
        checked["n"] += 1
        on_stage("checking", {"found": len(found), "to_verify": len(to_verify), "checked": checked["n"]})

    results = await rec.verify(ctx, to_verify, on_checked=page_done)
    verified = []
    for c in to_verify:
        r = results.get(c["id"])
        if not r or r["status"] != "verified":
            continue
        if ctx.seen.match(c["url"], (r["facts"] or {}).get("product_name")):
            continue
        verified.append({**c, "status": r["status"], "facts": r["facts"], "og_image": r.get("og_image")})
    on_stage("choosing", {"verified": len(verified)})
    by_id = {c["id"]: c for c in verified}
    picks: list[dict] = []
    near: list[dict] = []
    if verified:
        first = await rec.select(ctx, verified, PICKS)
        acc, rej = rec.enforce_rules(ctx, first["picks"], by_id, set())
        near = first["near_misses"] + [{"candidate_id": x.get("candidate_id"), "fails": x["fails"]} for x in rej]
        gap = rec.spread_gap(ctx, acc, PICKS)
        used = {a["candidate_id"] for a in acc} | {x.get("candidate_id") for x in rej}
        remaining = [c for c in verified if c["id"] not in used]
        if gap and remaining:
            on_stage("choosing", {"verified": len(verified), "repair": True})
            again = await rec.select(ctx, remaining, PICKS - len(acc) if len(acc) < PICKS else 2,
                                     fixed=acc, gap_note=f" that add {gap}")
            more, rej2 = rec.enforce_rules(ctx, again["picks"], by_id, set())
            per = {}
            for a in acc:
                per[a["retailer"]] = per.get(a["retailer"], 0) + 1
            for m in more:
                if len(acc) >= PICKS or per.get(m["retailer"], 0) >= 3:
                    continue
                per[m["retailer"]] = per.get(m["retailer"], 0) + 1
                acc.append(m)
            near += again["near_misses"] + [{"candidate_id": x.get("candidate_id"), "fails": x["fails"]} for x in rej2]
        picks = [{**p, "cand": by_id[p["candidate_id"]]} for p in acc[:PICKS]]
    # Near misses: no repeats of earlier rounds, of this round's picks, or of each other.
    listed = rec.SeenProducts()
    for p in picks:
        listed.add(p["cand"]["url"], p["cand"]["facts"].get("product_name"))
    near_out = []
    for m in near:
        try:
            cid = int(m.get("candidate_id"))
        except (TypeError, ValueError):
            continue
        c = by_id.get(cid)
        if not c or "already shown" in str(m.get("fails") or ""):
            continue
        name = (c["facts"] or {}).get("product_name") or c.get("title")
        if ctx.seen.match(c["url"], name) or listed.match(c["url"], name):
            continue
        listed.add(c["url"], name)
        near_out.append({"cand": c, "fails": _clip(m.get("fails"), 120), "note": _clip(m.get("note"), 200)})
        if len(near_out) >= 6:
            break
    return {"queries": [q["query"] for q in queries], "picks": picks, "near_misses": near_out,
            "stats": {"queries": len(queries), "found": len(found), "checked": len(to_verify), "verified": len(verified)}}


def pick_fields(p: dict) -> dict:
    """WsRec columns from a selector pick."""
    changed = str(p.get("changed") or "").strip().lower()[:40] or None
    variation = _clip(p.get("variation_of"), 200)
    new_type = changed == "new product type" or not variation
    return {"variation_of": None if new_type else variation, "changed": "new product type" if new_type else changed,
            "change_note": _clip(p.get("change_note"), 200), "new_type": new_type,
            "how_it_matches": _clip(p.get("how_it_matches"), 1200), "demand_evidence": _clip(p.get("demand_evidence"), 300)}


# ── Trend Bible ──────────────────────────────────────────────────────────────

TREND_BIBLE_PROMPT = """These are pages from a Trend Bible seasonal forecast. ALDI US buyers will use it to find white space in three categories: Home Storage, Tabletop & Candle, and Food Storage.

Summarise the directions that matter for those categories, in at most 250 words, as short lines:
- Season and key themes (name each theme in a few words)
- Colours (named colours or palettes)
- Patterns and motifs
- Materials and finishes
- Forms and product ideas
Mention the page a point comes from when it is clear, e.g. (p.12). Leave out consumer statistics and anything unrelated to these categories. Return plain text only."""


async def summarise_trend_bible(pages: list[bytes], *, ref_id: Optional[int] = None) -> str:
    content: list[dict] = []
    for jpg in pages[:20]:
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": base64.standard_b64encode(jpg).decode("utf-8")}})
    content.append({"type": "text", "text": TREND_BIBLE_PROMPT})
    data = await messages_create({"model": settings.aldi_recommend_fast_model, "max_tokens": MAX_TOKENS,
                                  "messages": [{"role": "user", "content": content}]},
                                 feature="ws_trend_bible", ref_type="ws_trend_bible", ref_id=ref_id)
    text = response_text(data).strip()
    if not text:
        raise RuntimeError(f"No summary came back (stop reason: {data.get('stop_reason')}).")
    return text[:4000]


def trend_bible_pages(data: bytes, filename: str) -> list[bytes]:
    """Up to 20 pages as small JPEGs (enough to read headings, swatches and captions)."""
    from analysis.catalogue_payload import encode_jpeg
    ext = (filename.rsplit(".", 1)[-1] if "." in filename else "").lower()
    if ext == "pdf":
        from pdf2image import convert_from_bytes
        imgs = convert_from_bytes(data, first_page=1, last_page=20, dpi=72)
    else:
        from PIL import Image
        imgs = [Image.open(io.BytesIO(data))]
    out = []
    for img in imgs:
        img.thumbnail((1400, 1400))
        out.append(encode_jpeg(img.convert("RGB"), quality=80, optimize=True))
    return out
