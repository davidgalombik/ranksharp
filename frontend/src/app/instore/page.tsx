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
  // Products Claude named as proof (2026-12-29). null/undefined = not asked
  // (older analysis); 0 = no product backs it.
  evidence_count?: number | null;
  // How the example photos were chosen (2026-12-30); explains an empty card.
  example_check?: { hero?: number; main?: number; checked?: number; tier?: "hero" | "main" | null; unchecked?: boolean } | null;
}

const CURRENCIES: Record<string, string> = { USD: "$", AUD: "A$", GBP: "£", EUR: "€" };

// In-store Trends runs one calendar month at a time (2026-12-01): every
// Set analyses a single "YYYY-MM". Labels: "Nov 2026" / "November 2026".
function monthLabel(month: string | null | undefined, long = false): string {
  if (!month) return "Multi-month (legacy)";
  const [y, m] = month.split("-").map(Number);
  return new Date(y, m - 1, 1).toLocaleString("en-GB", { month: long ? "long" : "short", year: "numeric" });
}

// The current calendar month in UTC, matching the backend's month buckets.
function currentMonth(): string {
  const d = new Date();
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
}

// NULL / undefined → "All countries". Otherwise the raw code
// ("US", "AU") — short enough to sit on a Set tab without wrapping.
function shortCountry(country: string | null | undefined): string {
  return country || "All countries";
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
  period_month: string | null;   // "YYYY-MM" the Set analysed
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
  period_month: string | null;   // "YYYY-MM"; null = legacy multi-month Set (hidden)
  country: string | null;
  retailer: string | null;   // null = all retailers in the country
  trend_count: number;
  item_count: number;
}

// One month button: analysable items shot that month at this country +
// retailer, and whether a Set exists for it.
interface MonthCount {
  month: string;
  item_count: number;
  has_set: boolean;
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
          // No photo clearly shows the trend (2026-12-29): say so rather
          // than show unrelated shelf photos.
          <div className="col-span-2 row-span-2 flex flex-col items-center justify-center gap-1 px-6 text-center">
            <span className="text-stone-300 text-2xl" aria-hidden="true">⌂</span>
            <span className="text-xs text-stone-500">No photo clearly shows this trend</span>
            {(() => {
              const c = trend.example_check;
              if (!c) return null;
              const why = (c.hero ?? 0) + (c.main ?? 0) === 0
                ? "No product in the photos is labelled with this trend's features."
                : `AI checked ${c.checked ?? 0} product photo${c.checked === 1 ? "" : "s"}; none clearly showed it.`;
              return <span className="text-[11px] text-stone-400 leading-snug">{why}</span>;
            })()}
          </div>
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
          {trend.evidence_count != null && (trend.evidence_count === 0 ? (
            <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-amber-100 text-amber-900"
                  title="Claude could not name a product it saw that clearly shows this trend. Treat it as a weak signal.">
              Weak evidence
            </span>
          ) : (
            <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-50 text-emerald-800"
                  title="Products Claude named as proof of this trend; they are shown first in the photos.">
              Backed by {trend.evidence_count} product{trend.evidence_count === 1 ? "" : "s"}
            </span>
          ))}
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
  // /sets has arrived. Until then (and until the month buttons know which
  // month to open) the page shows a loading state, not "no reports yet".
  const [metaLoaded, setMetaLoaded] = useState(false);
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

  // The month being analysed lives in the URL (?month=2026-11) so refresh
  // keeps it and deep links work (2026-12-01: replaced the relative "This
  // month / Last month / Last 3 months / All time" horizons, which counted
  // from the run date and filed Sets under the wrong month). With no
  // ?month, the newest month that has photos is selected.
  const [monthCounts, setMonthCounts] = useState<MonthCount[] | null>(null);
  const rawMonth = searchParams.get("month");
  const monthFromUrl = rawMonth && /^\d{4}-\d{2}$/.test(rawMonth) ? rawMonth : null;
  const selectedMonth: string =
    monthFromUrl
    ?? monthCounts?.find((m) => m.item_count > 0)?.month
    ?? currentMonth();
  const setSelectedMonth = (m: string) => {
    const p = new URLSearchParams(searchParams.toString());
    p.set("month", m);
    p.delete("window");
    p.delete("set");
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
    params.set("month", selectedMonth);
    fetch(`${API_BASE}/api/instore-trends/scope-counts?${params.toString()}`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (!cancelled) setScope(d); })
      .catch(() => { if (!cancelled) setScope(null); });
    return () => { cancelled = true; };
  }, [countryFilter, selectedMonth, sets]);

  // The 12 month buttons: item counts + ✓ at this country + retailer.
  useEffect(() => {
    let cancelled = false;
    const params = new URLSearchParams({ months: "12" });
    if (countryFilter !== null) params.set("country", countryFilter);
    if (retailerFilter !== null) params.set("retailer", retailerFilter);
    fetch(`${API_BASE}/api/instore-trends/month-counts?${params.toString()}`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (!cancelled) setMonthCounts(d ?? []); })
      .catch(() => { if (!cancelled) setMonthCounts([]); });
    return () => { cancelled = true; };
  }, [countryFilter, retailerFilter, sets]);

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
  const matchingSets = sets
    .filter((s) =>
      s.period_month === selectedMonth
      && s.country === countryFilter
      && s.retailer === retailerFilter
    )
    .sort((a, b) => a.run_at.localeCompare(b.run_at));
  // The Set we should fetch. If the URL points to a Set in this scope,
  // honor it (deep link). Otherwise the newest in scope. If none, undefined
  // → empty state ("no analysis for this scope yet").
  const effectiveSet: InStoreSet | undefined = (() => {
    const hit = activeSetKey ? matchingSets.find((s) => setKey(s) === activeSetKey) : undefined;
    return hit ?? (matchingSets.length ? matchingSets[matchingSets.length - 1] : undefined);
  })();
  // Stable string for effect deps — effectiveSet is a fresh object each render.
  const effectiveKey = effectiveSet ? setKey(effectiveSet) : undefined;

  const loadMeta = useCallback(async () => {
    // The Sets list — needed to decide what to fetch below. Kept separate
    // from the specific-Set fetch so a month click doesn't re-download it.
    // (2026-12-11: no longer waits for /?limit=20, which built 20 full
    // reports with every trend and match just to show the Clear all button
    // and held the page on "no reports yet" for 5–10 s.)
    try {
      const setsRes = await fetch(`${API_BASE}/api/instore-trends/sets`, { cache: "no-store" });
      if (setsRes.ok) setSets(await setsRes.json());
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setMetaLoaded(true);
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
  // Wait until the Sets and the month to open are known, so the page never
  // flashes an empty state while they load.
  const ready = metaLoaded && (monthFromUrl !== null || monthCounts !== null);
  useEffect(() => { if (ready) loadReport(effectiveKey); }, [ready, loadReport, effectiveKey]);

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
      // Always exactly one calendar month (2026-12-01).
      const params = new URLSearchParams();
      params.set("month", selectedMonth);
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

  const [repicking, setRepicking] = useState(false);
  const [repickNote, setRepickNote] = useState<string | null>(null);
  const repick = async (s: InStoreSet | null) => {
    if (!s && !confirm("Re-check the example photos of every in-store analysis? AI looks at each candidate photo and keeps only those that show the trend. It runs in the background for several minutes and costs about $2–5 in total.")) return;
    setRepicking(true); setRepickNote(null);
    try {
      const qs = s ? `?report_id=${s.report_id}&generation=${s.generation}` : "";
      const res = await fetch(`${API_BASE}/api/instore-trends/reselect-examples${qs}`, { method: "POST" });
      if (!res.ok) throw new Error(await res.text());
      if (s) { await loadReport(setKey(s)); setRepickNote("Photos re-picked for this analysis."); }
      else setRepickNote("Checking photos for every analysis in the background. Refresh in about 10 minutes.");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRepicking(false);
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
              ? <>Analysed <span className="font-medium text-stone-700">{report.retailer ?? report.country ?? "all-country"} · {monthLabel(report.period_month, true)} shelf photos</span> · {report.total_items_analysed.toLocaleString()} items</>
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
              disabled={monthCounts?.find((m) => m.month === selectedMonth)?.item_count === 0}
              title={`Analyse ${monthLabel(selectedMonth, true)} shelf photos`}
              className="px-3 py-1.5 rounded-lg bg-stone-900 text-white text-sm font-medium hover:bg-stone-700 disabled:opacity-40 disabled:cursor-not-allowed"
            >
              {report ? "Run new analysis" : "Run analysis"}
            </button>
          )}
          {sets.length > 0 && !running && (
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
              <option value={retailerFilter}>{retailerFilter} (no items this month)</option>
            )}
          </select>
        </div>
      )}

      {/* Month buttons (2026-12-01) — one per calendar month, newest
          first, 12 back. Picks which month's Sets you see AND the month
          the next Run / Try again analyses. Months with no shelf photos
          (at this country + retailer) are greyed out; ✓ = analysed. */}
      {!running && (
        <div className="flex items-start gap-2 flex-wrap">
          <span className="text-xs text-stone-400 font-medium uppercase tracking-wider pt-2">
            Month:
          </span>
          <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="Month">
            {(monthCounts ?? []).map((m) => {
              const active = m.month === selectedMonth;
              const empty = m.item_count === 0;
              const inProgress = m.month === currentMonth();
              return (
                <button
                  key={m.month}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  disabled={empty && !active}
                  onClick={() => setSelectedMonth(m.month)}
                  title={empty
                    ? `No shelf photos for ${monthLabel(m.month, true)} yet`
                    : `${m.item_count.toLocaleString()} items from ${monthLabel(m.month, true)}${m.has_set ? " · analysed" : ""}${inProgress ? " · month in progress" : ""}`}
                  className={clsx(
                    "flex flex-col items-start px-3 py-1.5 rounded-lg border text-left transition-colors",
                    active
                      ? "border-stone-900 bg-stone-900 text-white"
                      : empty
                        ? "border-stone-200 bg-stone-50 text-stone-300 cursor-not-allowed"
                        : "border-stone-200 bg-white text-stone-700 hover:border-stone-400",
                  )}
                >
                  <span className="text-xs font-semibold whitespace-nowrap">
                    {monthLabel(m.month)}{m.has_set ? " ✓" : ""}
                  </span>
                  <span className={clsx("text-[10px] whitespace-nowrap", active ? "text-stone-300" : empty ? "text-stone-300" : "text-stone-500")}>
                    {empty ? "no photos yet" : `${m.item_count.toLocaleString()} items${inProgress ? " · in progress" : ""}`}
                  </span>
                </button>
              );
            })}
          </div>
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
              Sets ({retailerFilter ?? shortCountry(countryFilter)} · {monthLabel(selectedMonth)}):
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
              <span className="text-stone-400">Month analysed: </span>
              <span className="font-medium text-stone-900">
                {monthLabel(report.period_month, true)}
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
          {/* Re-pick example photos: word rules shortlist, then an AI vision
              check keeps only photos that show the trend (2026-12-30).
              About 30 s for one analysis; results are saved. */}
          {effectiveSet && (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 pt-1 text-xs">
              <button type="button" disabled={repicking} onClick={() => repick(effectiveSet)}
                      className="font-semibold text-blue-700 hover:underline disabled:opacity-50">
                {repicking ? "Checking photos… about 30 s" : "↻ Re-pick example photos"}
              </button>
              <button type="button" disabled={repicking} onClick={() => repick(null)}
                      className="text-stone-500 hover:underline disabled:opacity-50">
                for every analysis
              </button>
              {repickNote && <span className="text-stone-500">{repickNote}</span>}
            </div>
          )}
        </div>
      )}

      {/* Trends */}
      {loading || !ready ? (
        <div className="space-y-3" role="status" aria-live="polite">
        <p className="flex items-center gap-2 text-sm text-stone-500">
          <span className="w-4 h-4 rounded-full border-2 border-stone-300 border-t-stone-700 animate-spin" aria-hidden="true" />
          {!ready ? "Loading analyses…" : "Loading the analysis…"}
        </p>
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
              <span className="text-stone-900">{monthLabel(selectedMonth, true)}</span>{" "}
              yet
            </p>
            <p className="text-sm mt-1">
              {monthCounts?.find((m) => m.month === selectedMonth)?.item_count === 0
                ? <>No shelf photos have been uploaded for {monthLabel(selectedMonth, true)} yet.</>
                : <>Click <em>Run analysis</em> above to analyse{" "}
                    {retailerFilter ? `${retailerFilter}'s ` : countryFilter ? `${countryFilter} ` : ""}{monthLabel(selectedMonth, true)} shelf photos.</>}
            </p>
            <p className="text-xs mt-3 text-stone-400">
              Other months, retailers and countries stay available — switch to view them.
              {" "}Months and retailers with a ✓ already have an analysis.
            </p>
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
