"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import { useSearchParams, usePathname, useRouter } from "next/navigation";
import clsx from "clsx";
import InStoreRecommendationsModal from "@/components/InStoreRecommendationsModal";
import InStoreTrendImageLightbox from "@/components/InStoreTrendImageLightbox";
import WhiteSpace from "@/components/WhiteSpace";

/** Small client button — opens the paginated recommendations modal. */
function InStoreViewAllButton({ trend }: { trend: InStoreTrend }) {
  const [open, setOpen] = useState(false);
  const count = trend.total_recommendation_count ?? trend.recommendations.length;
  return (
    <>
      <button
        onClick={() => setOpen(true)}
        className="mt-2 w-full text-xs font-medium text-amber-800 bg-amber-50 hover:bg-amber-100 border border-amber-200 rounded-lg px-3 py-1.5 transition-colors"
      >
        View all {count.toLocaleString()} recommended products →
      </button>
      {open && (
        <InStoreRecommendationsModal
          trendId={trend.id}
          trendName={trend.name}
          trendCategory={trend.category}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

// ── Types ────────────────────────────────────────────────────────────────────

interface InStoreTrendExample {
  id: number;
  product_name: string;
  category: string | null;
  subcategory: string | null;
  product_segment: string | null;
  image_id: number;
  has_crop: boolean;
  retailer: string | null;
}

interface InStoreTrendRecommendation {
  product_id: number;
  name: string;
  retailer_name: string | null;
  retailer_slug?: string | null;
  url: string;
  price: number | null;
  currency: string;
  primary_image_url: string | null;
  similarity: number;
  is_best_seller?: boolean;
}

interface InStoreTrend {
  id: number;
  name: string;
  description: string;
  rationale: string;
  category: string;
  status: string;
  // Buyer-voice momentum: emerging | noted | prominent | strong_focus |
  // shifting. null on trends generated before the buyer-voice prompt.
  momentum: string | null;
  item_count: number;
  momentum_pct: number | null;
  dominant_colours: string[];
  dominant_materials: string[];
  dominant_patterns: string[];
  dominant_styles: string[];
  dominant_taxonomy: string[];
  examples: InStoreTrendExample[];
  recommendations: InStoreTrendRecommendation[];
  // Total stored recommendation count (post image gate). Powers the
  // "View all N recommended products" button label. 0 hides the button.
  total_recommendation_count?: number;
}

const CURRENCIES: Record<string, string> = { USD: "$", AUD: "A$", GBP: "£", EUR: "€" };

// Human label for a calendar-month horizon. Matches the semantics in
// backend _month_range(): 1 = previous month only; N>=2 = trailing N
// calendar months including the current one.
// Compact horizon label for a Set tab, e.g. "This month", "Last 3 mo",
// "All time". Keeps tabs from wrapping. NULL / undefined → "All time".
function shortWindow(monthsWindow: number | null | undefined): string {
  if (monthsWindow == null) return "All time";
  if (monthsWindow === 0) return "This month";
  if (monthsWindow === 1) return "Last month";
  return `Last ${monthsWindow} mo`;
}

// NULL / undefined → "All countries". Otherwise the raw code
// ("US", "AU") — short enough to sit on a Set tab without wrapping.
function shortCountry(country: string | null | undefined): string {
  return country || "All countries";
}

// Horizons are relative to the run date (UTC calendar months, as the
// backend's _month_range), so a "Last month" Set run in September covers
// August. Pass the Set's run time to describe what it actually analysed.
function utcMonthStart(ref?: string | Date | null): Date {
  const d = ref ? new Date(typeof ref === "string" && !/[zZ]|[+-]\d\d:\d\d$/.test(ref) ? ref + "Z" : ref) : new Date();
  return new Date(d.getUTCFullYear(), d.getUTCMonth(), 1);
}

// The calendar months a horizon covers, as "YYYY-MM..YYYY-MM", counted
// from `ref` (a Set's run time) or from today.
function periodKey(monthsWindow: number | null | undefined, ref?: string | null): string {
  if (monthsWindow == null) return "all";
  const m = utcMonthStart(ref);
  const k = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
  if (monthsWindow === 0) return `${k(m)}..${k(m)}`;
  if (monthsWindow === 1) { const p = new Date(m.getFullYear(), m.getMonth() - 1, 1); return `${k(p)}..${k(p)}`; }
  return `${k(new Date(m.getFullYear(), m.getMonth() - (monthsWindow - 1), 1))}..${k(m)}`;
}

// A Set belongs under a horizon pill when it covers the same months the
// pill means today, whichever pill it was run under: a "This month" Set
// run in November is today's "Last month" (Nov). All-time only matches
// all-time.
function coversPill(s: { months_window: number | null; run_at: string }, pill: number | null): boolean {
  return periodKey(s.months_window, s.run_at) === periodKey(pill);
}

// "Aug 2026" / "Jul – Sep 2026" — the months a Set analysed.
function periodLabel(monthsWindow: number | null | undefined, ref?: string | null): string {
  if (monthsWindow == null) return "All time";
  const now = utcMonthStart(ref);
  const fmt = (d: Date) => d.toLocaleString("en-GB", { month: "short", year: "numeric" });
  if (monthsWindow === 0) return fmt(now);
  if (monthsWindow === 1) return fmt(new Date(now.getFullYear(), now.getMonth() - 1, 1));
  return `${fmt(new Date(now.getFullYear(), now.getMonth() - (monthsWindow - 1), 1))} – ${fmt(now)}`;
}

function describeWindow(monthsWindow: number | null | undefined, ref?: string | null): string {
  if (monthsWindow == null) return "all-time shelf photos";
  const now = utcMonthStart(ref);
  const fmt = (d: Date) =>
    d.toLocaleString("en-GB", { month: "short", year: "numeric" });
  if (monthsWindow === 0) {
    return `${ref ? "that" : "this"} month's shelf photos${ref ? "" : " so far"} (${fmt(now)})`;
  }
  if (monthsWindow === 1) {
    const prev = new Date(now.getFullYear(), now.getMonth() - 1, 1);
    return `${ref ? "the previous" : "last"} month's shelf photos (${fmt(prev)})`;
  }
  const start = new Date(now.getFullYear(), now.getMonth() - (monthsWindow - 1), 1);
  return `the last ${monthsWindow} months of shelf photos (${fmt(start)} – ${fmt(now)})`;
}

interface InStoreReport {
  id: number;
  week_start: string;
  title: string;
  summary: string;
  total_items_analysed: number;
  trend_count: number;
  // Time horizon + country of the Set actually being shown. null =
  // all time / all countries.
  months_window: number | null;
  country: string | null;
  retailer: string | null;
  // When the Set in view was run. Prefer over created_at (the week's first run).
  set_run_at: string | null;
  rising_trends: InStoreTrend[];
  new_trends: InStoreTrend[];
  declining_trends: InStoreTrend[];
  all_trends: InStoreTrend[];
  created_at: string;
}

interface TaskStatus {
  task_id: string;
  state: "PENDING" | "STARTED" | "PROGRESS" | "SUCCESS" | "FAILURE";
  pct: number;
  step: string;
}

interface InStoreSet {
  // Identity is (report_id, generation): generation numbers restart each
  // week, so alone they collide across reports.
  report_id: number;
  generation: number;
  run_at: string;
  months_window: number | null;
  country: string | null;
  retailer: string | null;   // null = all retailers in the country
  trend_count: number;
  item_count: number;
}

// What's runnable at the current country + horizon — powers the retailer
// dropdown (item counts + ✓ for scopes that already have a Set).
interface ScopeCounts {
  min_items: number;
  total_items: number;
  all_retailers_has_set: boolean;
  retailers: { name: string; item_count: number; has_set: boolean }[];
}

// ── Styles ────────────────────────────────────────────────────────────────────

const STATUS_STYLES: Record<string, string> = {
  rising: "bg-emerald-100 text-emerald-800",
  new: "bg-sky-100 text-sky-800",
  plateau: "bg-stone-100 text-stone-600",
  declining: "bg-rose-100 text-rose-800",
};

const STATUS_ICONS: Record<string, string> = {
  rising: "↑",
  new: "✦",
  plateau: "→",
  declining: "↓",
};

// Buyer-voice momentum badge — the vocabulary from the team's trend
// boards. Replaces the old status badge on trends that carry it.
const MOMENTUM_BADGE: Record<string, { label: string; cls: string }> = {
  emerging:     { label: "Emerging",     cls: "bg-sky-100 text-sky-800" },
  noted:        { label: "Noted",        cls: "bg-stone-100 text-stone-600" },
  prominent:    { label: "Prominent",    cls: "bg-amber-100 text-amber-800" },
  strong_focus: { label: "Strong focus", cls: "bg-emerald-100 text-emerald-800" },
  shifting:     { label: "Shifting",     cls: "bg-purple-100 text-purple-800" },
};

// ── Trend card ────────────────────────────────────────────────────────────────

function TrendCard({ trend }: { trend: InStoreTrend }) {
  const examples = trend.examples.slice(0, 4);
  // Buyer-voice descriptions run to 3 sentences and the card clamps at 3
  // lines; this reveals the full text + the one-line evidence rationale.
  const [expanded, setExpanded] = useState(false);
  // Index into trend.examples of the item open in the lightbox; null = closed.
  const [lightbox, setLightbox] = useState<number | null>(null);
  return (
    <article className="bg-white rounded-xl border border-stone-200 overflow-hidden hover:shadow-md transition-shadow flex flex-col">
      {lightbox !== null && (
        <InStoreTrendImageLightbox
          examples={trend.examples}
          index={lightbox}
          onClose={() => setLightbox(null)}
          onNavigate={setLightbox}
        />
      )}

      {/* Example image strip — cropped item thumbnails; click one to open
          the full shelf photo it came from in the lightbox. */}
      <div className="relative grid grid-cols-2 gap-px bg-stone-100 aspect-[3/2]">
        {examples.length > 0 ? (
          examples.map((ex, i) => (
            <div key={`${ex.id}-${i}`} className="relative bg-stone-50 overflow-hidden">
              {ex.has_crop ? (
                // `i` indexes the 4-tile slice, which is the head of
                // trend.examples — so it's also the lightbox start index.
                <button
                  type="button"
                  onClick={() => setLightbox(i)}
                  title={`${ex.product_name} — click to view the full shelf photo`}
                  aria-label={`View full shelf photo for ${ex.product_name}`}
                  className="block w-full h-full cursor-zoom-in group/tile"
                >
                  <img
                    src={`${API_BASE}/api/instore-catalogue/items/${ex.id}/image`}
                    alt={ex.product_name}
                    className="w-full h-full object-cover transition-transform duration-200 group-hover/tile:scale-[1.03]"
                  />
                </button>
              ) : (
                <div className="w-full h-full flex items-center justify-center text-stone-300 text-2xl">⌂</div>
              )}
            </div>
          ))
        ) : (
          <div className="col-span-2 row-span-2 flex items-center justify-center text-stone-300 text-2xl">⌂</div>
        )}
        {examples.length > 0 && examples.length < 4 &&
          Array.from({ length: 4 - examples.length }).map((_, i) => (
            <div key={`pad-${i}`} className="bg-stone-50" />
          ))}

        {trend.momentum && MOMENTUM_BADGE[trend.momentum] ? (
          <span className={clsx(
            "absolute top-2 right-2 px-2 py-0.5 rounded-full text-xs font-semibold shadow-sm",
            MOMENTUM_BADGE[trend.momentum].cls
          )}>
            {MOMENTUM_BADGE[trend.momentum].label}
          </span>
        ) : (
          // Legacy trends (pre buyer-voice prompt) keep the old status badge.
          <span className={clsx(
            "absolute top-2 right-2 px-2 py-0.5 rounded-full text-xs font-semibold shadow-sm",
            STATUS_STYLES[trend.status] || "bg-stone-100 text-stone-600"
          )}>
            {STATUS_ICONS[trend.status] || ""} {trend.status.charAt(0).toUpperCase() + trend.status.slice(1)}
            {trend.momentum_pct != null && ` ${trend.momentum_pct > 0 ? "+" : ""}${trend.momentum_pct.toFixed(0)}%`}
          </span>
        )}
      </div>

      <div className="p-4 space-y-3 flex flex-col flex-1">
        <div className="flex items-center gap-2 flex-wrap">
          <span className="text-xs font-medium text-stone-400 uppercase tracking-wider">
            {trend.category}
          </span>
          <span className="text-xs text-stone-400">· {trend.item_count} items</span>
        </div>

        <div>
          <h3 className="text-base font-semibold text-stone-900 leading-snug">{trend.name}</h3>
          <p className={clsx("text-sm text-stone-600 mt-1", !expanded && "line-clamp-3")}>
            {trend.description}
          </p>
          {expanded && trend.rationale && (
            <p className="text-xs text-stone-500 mt-2">
              <span className="font-medium text-stone-600">Evidence: </span>{trend.rationale}
            </p>
          )}
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="mt-1 text-xs font-medium text-stone-500 hover:text-stone-900 underline underline-offset-2"
          >
            {expanded ? "Show less" : "Read more"}
          </button>
        </div>

        {trend.dominant_colours.length > 0 && (
          <div className="flex flex-wrap gap-x-2.5 gap-y-1">
            {trend.dominant_colours.slice(0, 5).map((c) => (
              <span key={c} className="flex items-center gap-1 text-xs text-stone-600">
                <span
                  className="inline-block w-3 h-3 rounded-full border border-stone-200 flex-shrink-0"
                  style={{ backgroundColor: c }}
                  title={c}
                />
                {c}
              </span>
            ))}
          </div>
        )}

        {trend.dominant_materials.length > 0 && (
          <div className="flex flex-wrap gap-1">
            {trend.dominant_materials.slice(0, 5).map((m) => (
              <span key={m} className="text-xs bg-stone-50 text-stone-600 px-1.5 py-0.5 rounded">
                {m}
              </span>
            ))}
          </div>
        )}

        {trend.dominant_taxonomy.length > 0 && (
          <div className="flex flex-wrap gap-1">
            {trend.dominant_taxonomy.slice(0, 3).map((t) => (
              <span key={t} className="text-[10px] text-stone-500 bg-stone-50 px-1.5 py-0.5 rounded">
                {t}
              </span>
            ))}
          </div>
        )}

        {/* Matching online products */}
        {trend.recommendations && trend.recommendations.length > 0 && (
          <div className="mt-auto pt-3 border-t border-stone-100">
            <p className="text-[11px] font-medium text-stone-500 uppercase tracking-wider mb-2">
              Matching online products · {trend.total_recommendation_count ?? trend.recommendations.length}
            </p>
            <div className="grid grid-cols-3 gap-1.5">
              {trend.recommendations.slice(0, 6).map((r) => {
                const symbol = CURRENCIES[r.currency] || r.currency;
                return (
                  <a
                    key={r.product_id}
                    href={r.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="group block rounded-md overflow-hidden border border-stone-100 hover:border-stone-300 hover:shadow-sm transition-all bg-white"
                    title={`${r.name}${r.retailer_name ? " · " + r.retailer_name : ""} · ${(r.similarity * 100).toFixed(0)}% match`}
                  >
                    <div className="aspect-square bg-stone-50 overflow-hidden relative">
                      {r.primary_image_url ? (
                        <img
                          src={r.primary_image_url}
                          alt={r.name}
                          loading="lazy"
                          className="w-full h-full object-cover group-hover:scale-105 transition-transform"
                        />
                      ) : (
                        <div className="w-full h-full flex items-center justify-center text-stone-300 text-xl">⌂</div>
                      )}
                      {r.is_best_seller && (
                        <span className="absolute top-0.5 left-0.5 px-1 py-0 rounded-full text-[9px] font-semibold bg-amber-100 text-amber-800 border border-amber-200">
                          ★
                        </span>
                      )}
                      <span className="absolute bottom-0.5 right-0.5 text-[9px] font-semibold bg-white/85 text-stone-700 px-1 rounded">
                        {(r.similarity * 100).toFixed(0)}%
                      </span>
                    </div>
                    <div className="px-1.5 py-1">
                      <p className="text-[10px] text-stone-400 truncate">{r.retailer_name || "—"}</p>
                      <p className="text-[10px] text-stone-700 truncate leading-tight">{r.name}</p>
                      {r.price != null && (
                        <p className="text-[10px] font-semibold text-stone-800">
                          {symbol}{r.price.toFixed(2)}
                        </p>
                      )}
                    </div>
                  </a>
                );
              })}
            </div>
            {/* View all N recommended products — only when more exist
                than what fits in the 6-tile preview. */}
            {(trend.total_recommendation_count ?? 0) > 6 && (
              <InStoreViewAllButton trend={trend} />
            )}
          </div>
        )}
      </div>
    </article>
  );
}

// ── Main page ─────────────────────────────────────────────────────────────────

function InStoreTrendsPageInner() {
  const searchParams = useSearchParams();
  const pathname = usePathname();
  const router = useRouter();

  const [report, setReport] = useState<InStoreReport | null>(null);
  const [reports, setReports] = useState<InStoreReport[]>([]);
  const [sets, setSets] = useState<InStoreSet[]>([]);
  const [scope, setScope] = useState<ScopeCounts | null>(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState<TaskStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Cascading category → value filter (matches Product Trends). Value
  // is a trend NAME within the chosen category — buyers can pick "colour"
  // then narrow to a single named trend within it. Status dropdown was
  // removed 2026-09-10 — In-store never populated it meaningfully.
  const [categoryFilter, setCategoryFilter] = useState<string>("");
  const [valueFilter, setValueFilter] = useState<string>("");

  // Time horizon lives in the URL (?window=3) so refresh keeps it and
  // deep links work. Calendar semantics (see engine _month_range):
  //   0    = current month only ("This month")
  //   1    = previous full calendar month only ("Last month")
  //   3+   = trailing N calendar months including current
  //   "all"= no filter (map from null)
  // Default 3 on first visit so a fresh run reflects current shelves.
  const rawWindow = searchParams.get("window");
  const monthsWindow: number | null =
    rawWindow === "all" ? null
    : rawWindow != null && /^\d+$/.test(rawWindow) ? parseInt(rawWindow, 10)
    : 3;
  const setMonthsWindow = (v: number | null) => {
    const p = new URLSearchParams(searchParams.toString());
    p.set("window", v === null ? "all" : String(v));
    router.replace(`${pathname}?${p.toString()}`, { scroll: false });
  };

  // Country pill state (2026-09-10). Splits AU vs US shelf photos so
  // buyers don't conflate markets. Defaults to US on first visit
  // (matches today's data — every uploaded photo is US-tagged); the
  // moment AU uploads land, the AU pill becomes useful.
  //   ?country=us / au → that country only
  //   ?country=all     → mixed across every country (explicit)
  //   absent           → US (default)
  const rawCountry = searchParams.get("country");
  const countryFilter: string | null =
    rawCountry === "all" ? null
    : rawCountry === "au" ? "AU"
    : rawCountry === "us" ? "US"
    : "US";  // first-visit default
  const setCountryFilter = (v: string | null) => {
    const p = new URLSearchParams(searchParams.toString());
    p.set("country", v === null ? "all" : v.toLowerCase());
    // A retailer belongs to a country — changing country clears it.
    p.delete("retailer");
    router.replace(`${pathname}?${p.toString()}`, { scroll: false });
  };

  // Retailer scope (2026-09-10): a single store walk, or null for every
  // retailer in the country (market-level aggregate). URL-driven like the
  // rest. The dropdown is filtered by the country pill so the two can't
  // disagree.
  const retailerFilter: string | null = searchParams.get("retailer") || null;
  const setRetailerFilter = (v: string | null) => {
    const p = new URLSearchParams(searchParams.toString());
    if (v) p.set("retailer", v); else p.delete("retailer");
    router.replace(`${pathname}?${p.toString()}`, { scroll: false });
  };

  // Item counts + existing-Set marks for the current country + horizon.
  useEffect(() => {
    let cancelled = false;
    const params = new URLSearchParams();
    if (countryFilter !== null) params.set("country", countryFilter);
    if (monthsWindow !== null) params.set("months_window", String(monthsWindow));
    fetch(`${API_BASE}/api/instore-trends/scope-counts?${params.toString()}`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (!cancelled) setScope(d); })
      .catch(() => { if (!cancelled) setScope(null); });
    return () => { cancelled = true; };
  }, [countryFilter, monthsWindow, sets]);

  // Which Set to display, as "<report_id>-<generation>" in the URL so
  // refreshes stick and deep links work. Sets span many weekly reports
  // now (2026-09-28), so a bare generation number is ambiguous.
  // Undefined = auto-resolve to the newest Set in the current scope.
  const setKey = (s: { report_id: number; generation: number }) => `${s.report_id}-${s.generation}`;
  const rawSet = searchParams.get("set");
  const activeSetKey: string | undefined =
    rawSet != null && /^\d+-\d+$/.test(rawSet) ? rawSet : undefined;
  const switchSet = (s: InStoreSet) => {
    const p = new URLSearchParams(searchParams.toString());
    p.set("set", setKey(s));
    router.push(`${pathname}?${p.toString()}`);
  };

  // Sets whose horizon AND country match the current pills. Both
  // dimensions filter the view: pick "US" + "Last month" and you see
  // only Sets that were run with that exact pair. Legacy Sets have
  // country back-filled to 'US' by the migration.
  // Oldest → newest within the scope (the API already orders by run time;
  // the sort is a cheap guarantee since "last = newest" is relied on below).
  // Sets at this country + retailer are matched to the pill by the months
  // they actually analysed, not the pill they were run under (2026-12-01):
  // a "Last month" Set run on 10 Sept analysed August, so it is not Last
  // month on 1 Dec, while a "This month" Set run in November is.
  const placeSets = sets
    .filter((s) => s.country === countryFilter && s.retailer === retailerFilter)
    .sort((a, b) => a.run_at.localeCompare(b.run_at));
  const matchingSets = placeSets.filter((s) => coversPill(s, monthsWindow));
  // Same pill, other periods: listed as "Earlier periods", still openable.
  const earlierSets = placeSets
    .filter((s) => s.months_window === monthsWindow && !coversPill(s, monthsWindow))
    .reverse();
  const scopeSets = [...matchingSets, ...earlierSets];
  // The Set we should fetch. If the URL points to a Set in this scope,
  // honor it (deep link). Otherwise the newest in scope. If none, undefined
  // → empty state ("no analysis for this scope yet").
  const effectiveSet: InStoreSet | undefined = (() => {
    const hit = activeSetKey ? scopeSets.find((s) => setKey(s) === activeSetKey) : undefined;
    return hit ?? (matchingSets.length ? matchingSets[matchingSets.length - 1] : undefined);
  })();
  // Stable string for effect deps — effectiveSet is a fresh object each render.
  const effectiveKey = effectiveSet ? setKey(effectiveSet) : undefined;

  const loadMeta = useCallback(async () => {
    // Sets list + report list — needed to decide what to fetch below.
    // Kept separate from the specific-Set fetch so a pill click that
    // changes the horizon doesn't force re-downloading /sets.
    try {
      const [listRes, setsRes] = await Promise.all([
        fetch(`${API_BASE}/api/instore-trends/?limit=20`, { cache: "no-store" }),
        fetch(`${API_BASE}/api/instore-trends/sets`, { cache: "no-store" }),
      ]);
      if (listRes.ok) setReports(await listRes.json());
      if (setsRes.ok) setSets(await setsRes.json());
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  const loadReport = useCallback(async (key: string | undefined) => {
    setLoading(true);
    setError(null);
    try {
      if (key == null) {
        // Nothing to show — no Set in this scope.
        setReport(null);
        return;
      }
      const [reportId, gen] = key.split("-");
      const res = await fetch(
        `${API_BASE}/api/instore-trends/latest?report_id=${reportId}&generation=${gen}`,
        { cache: "no-store" },
      );
      if (res.status === 404) setReport(null);
      else if (res.ok) setReport(await res.json());
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  // Convenience refresh after a run / delete completes.
  const loadLatest = useCallback(async () => {
    await loadMeta();
    // loadReport will pick up automatically via the effect below once
    // sets updates, so no direct call here.
  }, [loadMeta]);

  useEffect(() => { loadMeta(); }, [loadMeta]);
  useEffect(() => { loadReport(effectiveKey); }, [loadReport, effectiveKey]);

  // Poll the running task
  useEffect(() => {
    if (!running || running.state === "SUCCESS" || running.state === "FAILURE") return;
    const t = setInterval(async () => {
      try {
        const res = await fetch(`${API_BASE}/api/instore-trends/task/${running.task_id}`);
        if (res.ok) {
          const next: TaskStatus = await res.json();
          setRunning(next);
          if (next.state === "SUCCESS") {
            setTimeout(() => { setRunning(null); loadLatest(); }, 800);
          } else if (next.state === "FAILURE") {
            setTimeout(() => setRunning(null), 2500);
          }
        }
      } catch { /* keep polling */ }
    }, 1500);
    return () => clearInterval(t);
  }, [running, loadLatest]);

  const runAnalysis = async (regenerate: boolean) => {
    setError(null);
    try {
      const endpoint = regenerate ? "regenerate" : "generate";
      // NOTE: check for null explicitly on months_window — 0 is a
      // valid value ("This month") but falsy in JS, so a plain
      // `monthsWindow ? …` would drop the param and back-end would
      // default to all-time.
      const params = new URLSearchParams();
      if (monthsWindow !== null) params.set("months_window", String(monthsWindow));
      if (countryFilter !== null) params.set("country", countryFilter);
      if (retailerFilter !== null) params.set("retailer", retailerFilter);
      const qs = params.toString() ? `?${params.toString()}` : "";
      const res = await fetch(`${API_BASE}/api/instore-trends/${endpoint}${qs}`, { method: "POST" });
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      setRunning({ task_id: data.task_id, state: "PENDING", pct: 2, step: "Queued…" });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const deleteSet = async (s: InStoreSet) => {
    const when = new Date(s.run_at).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
    if (!confirm(`Delete the Set run on ${when}? This removes every trend + recommendation in it. Can't be undone.`)) return;
    try {
      // Address the Set by ITS report, not whatever report is newest —
      // Sets in one scope can span several weekly reports.
      const res = await fetch(
        `${API_BASE}/api/instore-trends/reports/${s.report_id}/generations/${s.generation}`,
        { method: "DELETE" }
      );
      if (!res.ok) {
        let detail: string;
        try { const j = await res.json(); detail = j.detail || JSON.stringify(j); }
        catch { detail = await res.text(); }
        throw new Error(detail);
      }
      // Drop any explicit ?set= so the view auto-resolves to the newest
      // remaining Set in scope (or the empty state), then refresh.
      if (activeSetKey === setKey(s)) {
        const p = new URLSearchParams(searchParams.toString());
        p.delete("set");
        router.replace(`${pathname}?${p.toString()}`, { scroll: false });
      }
      await loadLatest();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const clearAll = async () => {
    if (!confirm("Delete every in-store trend report and trend? This can't be undone.")) return;
    try {
      await fetch(`${API_BASE}/api/instore-trends/clear`, { method: "DELETE" });
      await loadLatest();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const trends = (report?.all_trends ?? []).filter((t) => {
    if (categoryFilter && t.category !== categoryFilter) return false;
    if (valueFilter && t.name !== valueFilter) return false;
    return true;
  });

  const categories = Array.from(new Set((report?.all_trends ?? []).map((t) => t.category)));
  // Values available in the selected category — the trend names Claude
  // produced for that category in this Set. Sorted alphabetically.
  const valuesInCategory = categoryFilter
    ? Array.from(new Set(
        (report?.all_trends ?? [])
          .filter((t) => t.category === categoryFilter)
          .map((t) => t.name)
      )).sort((a, b) => a.localeCompare(b))
    : [];

  // Cascading clear: switching category resets any deeper value filter,
  // otherwise a stale value from a prior category would filter to zero.
  useEffect(() => { setValueFilter(""); }, [categoryFilter]);

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-2xl font-bold text-stone-900">In-store Trends</h1>
          <p className="text-sm text-stone-500 mt-0.5">
            {report
              ? <>Analysed <span className="font-medium text-stone-700">{report.retailer ?? report.country ?? "all-country"} · {describeWindow(report.months_window, report.set_run_at ?? report.created_at)}</span> · {report.total_items_analysed.toLocaleString()} items</>
              : <>Trends synthesised across the In-store Products catalogue</>}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {report && !running && (
            <button
              onClick={() => runAnalysis(true)}
              className="px-3 py-1.5 rounded-lg border border-stone-200 text-sm font-medium hover:border-stone-400"
              title="Generate a fresh set of trends without deleting the previous one"
            >
              ↻ Try again
            </button>
          )}
          {!running && (
            <button
              onClick={() => runAnalysis(false)}
              className="px-3 py-1.5 rounded-lg bg-stone-900 text-white text-sm font-medium hover:bg-stone-700"
            >
              {report ? "Run new analysis" : "Run analysis"}
            </button>
          )}
          {reports.length > 0 && !running && (
            <button
              onClick={clearAll}
              className="px-3 py-1.5 rounded-lg border border-red-200 text-red-700 text-sm font-medium hover:border-red-400"
            >
              Clear all
            </button>
          )}
        </div>
      </div>

      {/* Country pill selector — splits AU vs US shelves so buyers
          don't mix markets. Default US (matches today's data — all
          uploads to date are US-tagged). Same pill-vs-Set semantics
          as the horizon row: picking a country filters the visible
          Set + is the country the NEXT Run / Try Again will use. */}
      {!running && (
        <div className="flex items-center gap-2 flex-wrap">
          <span className="text-xs text-stone-400 font-medium uppercase tracking-wider">
            Country:
          </span>
          {([
            { label: "US",             value: "US",  title: "US shelf photos only" },
            { label: "AU",             value: "AU",  title: "Australian shelf photos only" },
            { label: "All countries",  value: null,  title: "Mixed across every country (blends AU + US signals)" },
          ] as { label: string; value: string | null; title: string }[]).map((opt) => {
            const active = countryFilter === opt.value;
            return (
              <button
                key={String(opt.value)}
                type="button"
                onClick={() => setCountryFilter(opt.value)}
                title={opt.title}
                className={clsx(
                  "px-3 py-1 rounded-full text-xs font-semibold border transition-colors",
                  active
                    ? "border-stone-900 bg-stone-900 text-white"
                    : "border-stone-200 bg-white text-stone-600 hover:border-stone-400"
                )}
              >
                {opt.label}
              </button>
            );
          })}

          {/* Retailer dropdown — a single store walk, or the whole
              country. Filtered by the country pill. Shows hero/main item
              counts at the current horizon (so you know before clicking
              Run whether there's enough to cluster) and ✓ where a Set
              already exists at this scope. */}
          <span className="text-xs text-stone-400 font-medium uppercase tracking-wider ml-3">
            Retailer:
          </span>
          <select
            value={retailerFilter ?? ""}
            onChange={(e) => setRetailerFilter(e.target.value || null)}
            className="border border-stone-200 rounded-lg px-2.5 py-1 text-xs font-semibold bg-white focus:outline-none max-w-[260px]"
          >
            <option value="">
              All retailers
              {scope ? ` (${scope.total_items.toLocaleString()} items)` : ""}
              {scope?.all_retailers_has_set ? " ✓" : ""}
            </option>
            {(scope?.retailers ?? []).map((r) => {
              const tooFew = scope ? r.item_count < scope.min_items : false;
              return (
                <option key={r.name} value={r.name} disabled={tooFew}>
                  {r.name} ({r.item_count.toLocaleString()} item{r.item_count === 1 ? "" : "s"}
                  {tooFew ? " — too few" : ""})
                  {r.has_set ? " ✓" : ""}
                </option>
              );
            })}
            {/* Keep a deep-linked retailer selectable even if it has no
                items at this horizon, so the URL doesn't silently reset. */}
            {retailerFilter && !(scope?.retailers ?? []).some((r) => r.name === retailerFilter) && (
              <option value={retailerFilter}>{retailerFilter} (no items at this horizon)</option>
            )}
          </select>
        </div>
      )}

      {/* Time-window pill selector — sets the horizon the NEXT Run /
          Try Again will analyse. Doesn't refetch on its own; buyer
          picks then hits the button. Default is Last 3 months so a
          fresh run reflects current shelves rather than every photo
          ever uploaded. Hidden while an analysis is running. */}
      {!running && (
        <div className="flex items-center gap-2 flex-wrap">
          <span className="text-xs text-stone-400 font-medium uppercase tracking-wider">
            Analyse:
          </span>
          {([
            // Calendar semantics — see _month_range() in the engine.
            { label: "This month",    value: 0,    title: "Current calendar month only (whatever's been uploaded this month so far)" },
            { label: "Last month",    value: 1,    title: "The previous complete calendar month (e.g. August when today is in September)" },
            { label: "Last 3 months", value: 3,    title: "Trailing 3 calendar months including this one" },
            { label: "Last 6 months", value: 6,    title: "Trailing 6 calendar months including this one" },
            { label: "All time",      value: null, title: "Every shelf photo ever uploaded" },
          ] as { label: string; value: number | null; title: string }[]).map((opt) => {
            const active = monthsWindow === opt.value;
            return (
              <button
                key={String(opt.value)}
                onClick={() => setMonthsWindow(opt.value)}
                title={opt.title}
                className={clsx(
                  "px-3 py-1 rounded-full text-xs font-semibold border transition-colors",
                  active
                    ? "border-stone-900 bg-stone-900 text-white"
                    : "border-stone-200 bg-white text-stone-600 hover:border-stone-400"
                )}
              >
                {opt.label}
              </button>
            );
          })}
          <span className="text-xs text-stone-400 ml-1">
            (applies to the next Run / Try again)
          </span>
        </div>
      )}

      {/* Set tabs — every run in the current scope (country · retailer ·
          horizon), oldest → newest, regardless of which weekly report it
          landed on. Numbered by position in the scope (the backend's
          generation number restarts weekly, so it's meaningless here)
          and labelled with the run date. ✨ = newest; × deletes with
          confirm. Hidden when there's only one Set. */}
      {!running && matchingSets.length > 1 && report && (() => {
        const latestKey = setKey(matchingSets[matchingSets.length - 1]);
        const currentKey = effectiveKey ?? latestKey;
        return (
          <div className="flex items-center gap-2 flex-wrap">
            <span className="text-xs text-stone-400 font-medium uppercase tracking-wider">
              Sets ({retailerFilter ?? shortCountry(countryFilter)} · {shortWindow(monthsWindow)}):
            </span>
            {matchingSets.map((s, idx) => {
              const k = setKey(s);
              const active = k === currentKey;
              const isLatest = k === latestKey;
              const when = new Date(s.run_at).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
              return (
                <div
                  key={k}
                  className={clsx(
                    "inline-flex items-stretch rounded-lg overflow-hidden border transition-colors",
                    active
                      ? "border-stone-900 bg-stone-900 text-white"
                      : "border-stone-200 bg-white text-stone-600 hover:border-stone-400"
                  )}
                  title={`Run ${new Date(s.run_at).toLocaleString()} · ${s.trend_count} trend${s.trend_count === 1 ? "" : "s"} · ${s.item_count.toLocaleString()} items analysed`}
                >
                  <button
                    type="button"
                    onClick={() => switchSet(s)}
                    className="px-3 py-1 text-xs font-medium"
                  >
                    Set {idx + 1}
                    <span className={clsx(
                      "ml-1.5 text-[10px] font-normal",
                      active ? "text-stone-300" : "text-stone-400",
                    )}>
                      · {when}
                    </span>
                    {isLatest && " ✨"}
                  </button>
                  <button
                    type="button"
                    onClick={() => deleteSet(s)}
                    title={`Delete the Set run on ${when}`}
                    aria-label={`Delete the Set run on ${when}`}
                    className={clsx(
                      "px-1.5 text-xs border-l transition-colors",
                      active
                        ? "border-stone-700 hover:bg-stone-800"
                        : "border-stone-200 text-stone-400 hover:bg-red-50 hover:text-red-600",
                    )}
                  >×</button>
                </div>
              );
            })}
          </div>
        );
      })()}

      {/* Progress */}
      {running && (
        <div className="bg-white border border-stone-200 rounded-xl p-4 space-y-2">
          <div className="flex items-center justify-between text-sm">
            <span className="text-stone-700 font-medium">
              {running.state === "FAILURE" ? "Failed" : "Analysing…"}
            </span>
            <span className="text-stone-500">{running.pct}%</span>
          </div>
          <div className="w-full bg-stone-100 rounded-full h-1.5 overflow-hidden">
            <div
              className={clsx(
                "h-full transition-all duration-500",
                running.state === "FAILURE" ? "bg-rose-500" : "bg-stone-900"
              )}
              style={{ width: `${running.pct}%` }}
            />
          </div>
          <p className="text-xs text-stone-500">{running.step}</p>
        </div>
      )}

      {error && (
        <div className="bg-rose-50 border border-rose-200 rounded-lg p-3 text-sm text-rose-700">
          {error}
        </div>
      )}

      {/* Filters — same shape as Product Trends: pick a category and
          a cascading value dropdown appears listing the trend names
          within that category for this Set. Status dropdown removed
          (never populated meaningfully by In-store). */}
      {report && (report.all_trends.length > 0) && (
        <div className="flex items-end gap-3 flex-wrap">
          <div>
            <label className="block text-xs font-medium text-stone-500 mb-1">Category</label>
            <select
              value={categoryFilter}
              onChange={(e) => setCategoryFilter(e.target.value)}
              className="border border-stone-200 rounded-lg px-3 py-1.5 text-sm bg-white focus:outline-none"
            >
              <option value="">All categories</option>
              {categories.map((c) => (
                <option key={c} value={c}>{c.charAt(0).toUpperCase() + c.slice(1)}</option>
              ))}
            </select>
          </div>
          {categoryFilter && valuesInCategory.length > 0 && (
            <div>
              <label className="block text-xs font-medium text-stone-500 mb-1">
                {categoryFilter.charAt(0).toUpperCase() + categoryFilter.slice(1)}
              </label>
              <select
                value={valueFilter}
                onChange={(e) => setValueFilter(e.target.value)}
                className="border border-stone-200 rounded-lg px-3 py-1.5 text-sm bg-white focus:outline-none"
              >
                <option value="">All {categoryFilter}s</option>
                {valuesInCategory.map((v) => (
                  <option key={v} value={v}>{v}</option>
                ))}
              </select>
            </div>
          )}
        </div>
      )}

      {/* Report summary — surfaces WHEN the report was generated and
          WHAT time period it analysed, since those are the two facts
          buyers most often want to verify at a glance. The report row's
          `week_start` is a bucket key (the Monday of the run's week)
          and misleading as a date, so we use `created_at` instead. */}
      {report && effectiveSet && !coversPill(effectiveSet, monthsWindow) && (
        <div className="bg-amber-50 border border-amber-200 rounded-xl px-4 py-3 text-sm text-amber-900 flex flex-wrap items-center gap-x-3 gap-y-1">
          <span>
            You&apos;re viewing an earlier Set: it was run on{" "}
            {new Date(effectiveSet.run_at).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })}{" "}
            and covers <strong>{periodLabel(effectiveSet.months_window, effectiveSet.run_at)}</strong>, not{" "}
            {periodLabel(monthsWindow)}.
          </span>
          <button
            type="button"
            onClick={() => { const p = new URLSearchParams(searchParams.toString()); p.delete("set"); router.push(`${pathname}?${p.toString()}`); }}
            className="font-semibold underline"
          >Back to {periodLabel(monthsWindow)}</button>
        </div>
      )}

      {report && (
        <div className="bg-white border border-stone-200 rounded-xl p-5 space-y-2">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
            <span className="text-stone-500">
              <span className="text-stone-400">Date report run: </span>
              <span className="font-medium text-stone-900">
                {/* The Set's own run time; created_at is the WEEK's first run. */}
                {new Date(report.set_run_at ?? report.created_at).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })}
              </span>
            </span>
            <span className="text-stone-500">
              <span className="text-stone-400">Period analysed: </span>
              <span className="font-medium text-stone-900">
                {periodLabel(report.months_window, report.set_run_at ?? report.created_at)}
              </span>
              {report.months_window === 0 && monthsWindow !== 0 && (
                <span className="text-stone-400">
                  {" "}(run part-way through the month: photos up to{" "}
                  {new Date(report.set_run_at ?? report.created_at).toLocaleDateString("en-GB", { day: "numeric", month: "short" })})
                </span>
              )}
            </span>
            <span className="text-stone-500">
              <span className="text-stone-400">Country: </span>
              <span className="font-medium text-stone-900">
                {shortCountry(report.country)}
              </span>
            </span>
            <span className="text-stone-500">
              <span className="text-stone-400">Retailer: </span>
              <span className="font-medium text-stone-900">
                {report.retailer ?? "All retailers"}
              </span>
            </span>
            <span className="text-stone-500">
              <span className="text-stone-400">Time period: </span>
              <span className="font-medium text-stone-900">
                {shortWindow(report.months_window)}
              </span>
            </span>
            <span className="text-stone-400">
              {report.total_items_analysed.toLocaleString()} items · {report.trend_count} trends
            </span>
          </div>
          {/* Skipping `report.title` — Claude generates it with a
              'week of {week_start}' phrasing that's misleading (that
              date is a bucket key, not the run date) and duplicates
              the meta row above. The summary carries the actual
              value from Claude. */}
          <p className="text-sm text-stone-600">{report.summary}</p>
        </div>
      )}

      {/* Trends */}
      {loading ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-5">
          {Array.from({ length: 6 }).map((_, i) => (
            <div key={i} className="bg-white border border-stone-200 rounded-xl overflow-hidden animate-pulse">
              <div className="aspect-[3/2] bg-stone-100" />
              <div className="p-4 space-y-2">
                <div className="h-3 bg-stone-100 rounded w-1/3" />
                <div className="h-4 bg-stone-100 rounded w-2/3" />
                <div className="h-3 bg-stone-100 rounded w-full" />
              </div>
            </div>
          ))}
        </div>
      ) : !report ? (
        // Two distinct empty states: no runs at ALL vs no runs at the
        // currently-selected horizon. The second is the more common one
        // once the buyer starts flipping pills.
        sets.length === 0 ? (
          <div className="text-center py-20 text-stone-400 bg-white border border-stone-200 rounded-xl">
            <p className="text-4xl mb-3">⌂</p>
            <p className="font-medium text-stone-700">No in-store trend reports yet</p>
            <p className="text-sm mt-1">Click <em>Run analysis</em> above to generate the first one.</p>
            <p className="text-xs mt-2">
              Requires items in the In-store Products catalogue with embeddings.
              New uploads get embeddings automatically; older items need a one-time backfill (admin).
            </p>
          </div>
        ) : (
          <div className="text-center py-20 text-stone-400 bg-white border border-stone-200 rounded-xl">
            <p className="text-4xl mb-3">📅</p>
            <p className="font-medium text-stone-700">
              No analysis for{" "}
              <span className="text-stone-900">{retailerFilter ?? shortCountry(countryFilter)}</span> ·{" "}
              <span className="text-stone-900">{shortWindow(monthsWindow)}{monthsWindow != null && ` (${periodLabel(monthsWindow)})`}</span>{" "}
              yet
            </p>
            <p className="text-sm mt-1">
              Click <em>Run new analysis</em> above to analyse{" "}
              {retailerFilter ? `${retailerFilter}'s ` : countryFilter ? `${countryFilter} ` : ""}{describeWindow(monthsWindow)}.
            </p>
            <p className="text-xs mt-3 text-stone-400">
              Runs at other retailers / countries / horizons stay available — switch scope to view them.
              {" "}Retailers with a ✓ in the dropdown already have a Set for {periodLabel(monthsWindow)}.
            </p>
            {earlierSets.length > 0 && (
              <div className="mt-4 flex flex-wrap justify-center items-center gap-2 text-xs">
                <span className="text-stone-500">Earlier periods:</span>
                {earlierSets.map((s) => (
                  <button
                    key={setKey(s)}
                    type="button"
                    onClick={() => switchSet(s)}
                    className="px-3 py-1 rounded-lg border border-stone-200 bg-white text-stone-700 hover:border-stone-400"
                  >
                    {periodLabel(s.months_window, s.run_at)} · run{" "}
                    {new Date(s.run_at).toLocaleDateString("en-GB", { day: "numeric", month: "short" })}
                  </button>
                ))}
              </div>
            )}
          </div>
        )
      ) : trends.length === 0 ? (
        <div className="text-center py-20 text-stone-400">
          <p>No trends match your filters.</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-5">
          {trends.map((t) => (
            <TrendCard key={t.id} trend={t} />
          ))}
        </div>
      )}

      {/* Previous reports */}
      {reports.length > 1 && (
        <div className="pt-6 border-t border-stone-200">
          <h3 className="text-sm font-semibold text-stone-700 mb-3">Previous reports</h3>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
            {reports.slice(1).map((r) => (
              <div key={r.id} className="bg-white border border-stone-200 rounded-lg p-3 hover:shadow-sm transition-shadow">
                <p className="text-xs text-stone-400">
                  {new Date(r.week_start).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })}
                  {" · "}{r.trend_count} trends
                </p>
                <p className="text-sm font-medium text-stone-900 mt-0.5 line-clamp-2">{r.title}</p>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

// useSearchParams() requires a Suspense boundary during static
// prerender, otherwise the Vercel build fails
// ("useSearchParams() should be wrapped in a suspense boundary").
export default function InStoreTrendsPage() {
  return (
    <Suspense fallback={<div className="p-8 text-sm text-stone-400">Loading in-store trends…</div>}>
      <InStoreTabs />
    </Suspense>
  );
}

// Two views (2026-11-29): the existing In-store trends page, unchanged, and
// White Space (month → three category reports). The view lives in the URL
// (?view=whitespace&month=YYYY-MM&ws=<report id>&step=N) so links and
// refreshes keep the place.
function InStoreTabs() {
  const searchParams = useSearchParams();
  const pathname = usePathname();
  const router = useRouter();
  const view = searchParams.get("view") === "whitespace" ? "whitespace" : "trends";
  const setParams = (updates: Record<string, string | null>) => {
    const p = new URLSearchParams(searchParams.toString());
    for (const [k, v] of Object.entries(updates)) {
      if (v === null || v === "") p.delete(k); else p.set(k, v);
    }
    const qs = p.toString();
    router.push(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  };
  const tab = (key: "trends" | "whitespace", label: string) => (
    <button type="button" role="tab" aria-selected={view === key}
            onClick={() => setParams(key === "whitespace" ? { view: "whitespace" } : { view: null, month: null, ws: null, step: null })}
            className={clsx("px-4 py-2 rounded-lg text-sm transition-colors",
              view === key ? "bg-stone-900 text-white font-semibold" : "text-stone-600 font-medium hover:bg-stone-100")}>
      {label}
    </button>
  );
  const num = (k: string) => { const v = searchParams.get(k); return v && /^\d+$/.test(v) ? Number(v) : null; };
  return (
    <div className="space-y-5">
      <div role="tablist" aria-label="In-store views" className="flex gap-1 bg-white border border-stone-200 rounded-xl p-1 w-fit">
        {tab("trends", "In-store trends")}
        {tab("whitespace", "White Space")}
      </div>
      {view === "whitespace" ? (
        <WhiteSpace
          month={searchParams.get("month")}
          reportId={num("ws")}
          step={num("step")}
          onNavigate={({ month, report, step }) => setParams({
            ...(month !== undefined ? { month } : {}),
            ...(report !== undefined ? { ws: report === null ? null : String(report) } : {}),
            ...(step !== undefined ? { step: step === null ? null : String(step) } : {}),
          })}
        />
      ) : (
        <InStoreTrendsPageInner />
      )}
    </div>
  );
}
