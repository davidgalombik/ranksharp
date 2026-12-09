"use client";
/**
 * In-store White Space, steps 1 and 2 (2026-11-29).
 *
 * Month → three category reports (Home Storage, Tabletop & Candle, Food
 * Storage). Step 1: upload the ALDI range, check the extracted table.
 * Step 2: coverage check of the month's in-store themes against the range,
 * edited and approved by the team. Step 3 (white-space search) comes next.
 * Spec: "White Space Discovery – Build Spec for In-store Trends".
 */
import { useCallback, useEffect, useRef, useState } from "react";
import clsx from "clsx";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const WS = `${API_BASE}/api/instore-whitespace`;

interface Analysis {
  report_id: number; generation: number; run_at: string | null; country: string | null; retailer: string | null;
  months_window: number | null; trend_count: number; item_count: number; is_default: boolean; label: string;
  kind?: "combined";                     // the month's retailer analyses read together (report_id 0)
  set_keys?: string; period_month?: string | null;
}
interface Counts { covered: number; thin: number; gap: number; no_fit: number; on: number }
interface ReportSummary {
  id: number; month: string; category: string; label: string;
  range_status: "empty" | "extracting" | "ready" | "failed"; range_error: string | null; item_count: number;
  range_checked_at: string | null; coverage_status: "none" | "queued" | "running" | "ready" | "failed";
  coverage_error: string | null; coverage_counts: Counts; gaps_approved_at: string | null;
  ws_rounds: number; ws_picks: number; ws_running: boolean;
}
interface TrendBible { id: number; name: string; status: "pending" | "done" | "failed"; notes: string | null; error: string | null }
interface Upload { id: number; filename: string; display_name: string; page: number; status: string; error: string | null; image_url: string }
interface Item {
  id?: number; upload_id?: number | null; bbox?: number[] | null;
  name: string; type: string; material: string; colour: string; pattern: string; theme: string;
  _key: string;
}
interface CoverageRow {
  trend_id: number; theme: string; theme_type: string | null; item_count: number;
  result: "covered" | "thin" | "gap" | "no_fit"; aldi_match: string; gap_kind: string;
  search_ideas: string[]; reason: string; on: boolean;
  aldi_item_ids?: number[];                       // ALDI range products that carry the theme
  retailers?: { name: string; count: number }[];   // where the theme was seen in store
  retailer_count?: number;                        // combined analyses: retailers that showed it
}
interface ReportDetail extends ReportSummary {
  retailer_total?: number | null;
  uploads: Upload[]; items: Omit<Item, "_key">[]; coverage: CoverageRow[];
  coverage_analysis: (Analysis & { checked_at: string }) | null; analysis: Analysis | null; updated_at: string | null;
}

const FIELDS: { key: keyof Omit<Item, "_key" | "id" | "upload_id" | "bbox">; label: string }[] = [
  { key: "name", label: "ALDI product" }, { key: "type", label: "Type" }, { key: "material", label: "Material" },
  { key: "colour", label: "Colour" }, { key: "pattern", label: "Pattern / motif" }, { key: "theme", label: "Theme" },
];
const RESULT_LABEL: Record<string, string> = { covered: "Covered", thin: "Thin", gap: "Gap", no_fit: "Doesn't fit" };
const RESULT_STYLE: Record<string, string> = {
  covered: "bg-emerald-100 text-emerald-900", thin: "bg-amber-100 text-amber-900",
  gap: "bg-blue-100 text-blue-900", no_fit: "bg-stone-100 text-stone-700",
};
const KIND_LABEL: Record<string, string> = {
  missing_theme: "Missing theme", trend_on_existing: "Trend on existing product", thin_season: "Thin season", "": "—",
};

function monthLabel(m: string): string {
  const [y, mo] = m.split("-").map(Number);
  return new Date(y, mo - 1, 1).toLocaleDateString("en-GB", { month: "long", year: "numeric" });
}
function shiftMonth(m: string, by: number): string {
  const [y, mo] = m.split("-").map(Number);
  const d = new Date(y, mo - 1 + by, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}
function thisMonth(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}
let keySeq = 0;
const withKeys = (items: Omit<Item, "_key">[]): Item[] => items.map((i) => ({ ...i, _key: `k${i.id ?? `n${++keySeq}`}` }));

async function api<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, { cache: "no-store", ...init });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || `Request failed (${res.status})`);
  }
  return res.json();
}

function useDebounced(fn: () => void, delay: number, deps: unknown[]) {
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    const t = setTimeout(fn, delay);
    return () => clearTimeout(t);
  }, deps); // eslint-disable-line react-hooks/exhaustive-deps
}

function StepDot({ state, n }: { state: "done" | "now" | "todo"; n: number }) {
  return (
    <span className={clsx("w-[22px] h-[22px] flex-shrink-0 rounded-full flex items-center justify-center text-[11px] font-bold",
      state === "done" ? "bg-emerald-600 text-white" : state === "now" ? "bg-amber-600 text-white" : "bg-white text-stone-500 border border-stone-300")}>
      {state === "done" ? "✓" : n}
    </span>
  );
}

// ── Root ──────────────────────────────────────────────────────────────────────

export default function WhiteSpace({ month, reportId, step, onNavigate }: {
  month: string | null; reportId: number | null; step: number | null;
  onNavigate: (p: { month?: string | null; report?: number | null; step?: number | null }) => void;
}) {
  const m = month || thisMonth();
  return reportId
    ? <ReportView reportId={reportId} step={step} onNavigate={onNavigate} />
    : <MonthView month={m} onNavigate={onNavigate} />;
}

// ── Month overview ────────────────────────────────────────────────────────────

function MonthView({ month, onNavigate }: { month: string; onNavigate: (p: { month?: string | null; report?: number | null; step?: number | null }) => void }) {
  const [data, setData] = useState<{ analysis: Analysis | null; trend_bible: TrendBible | null; reports: ReportSummary[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [changing, setChanging] = useState(false);
  const [analyses, setAnalyses] = useState<Analysis[] | null>(null);

  const load = useCallback(async () => {
    try { setData(await api(`${WS}/months/${month}`)); setError(null); }
    catch (e) { setError(e instanceof Error ? e.message : "Could not load"); }
  }, [month]);
  useEffect(() => { setData(null); load(); }, [load]);
  const busy = !!data && (data.trend_bible?.status === "pending" ||
    data.reports.some((r) => r.range_status === "extracting" || r.ws_running || ["queued", "running"].includes(r.coverage_status)));
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(load, 4000);
    return () => clearInterval(t);
  }, [busy, load]);

  async function openChange() {
    setChanging(true);
    if (!analyses) setAnalyses(await api<Analysis[]>(`${WS}/analyses`).catch(() => [] as Analysis[]));
  }
  async function pickAnalysis(v: string) {
    const [rid, gen] = v === "default" ? [null, null] : v === "combined" ? [0, 0] : v.split(":").map(Number);
    await api(`${WS}/months/${month}/analysis`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ report_id: rid, generation: gen }),
    });
    setChanging(false);
    load();
  }

  const months = Array.from({ length: 10 }, (_, i) => shiftMonth(thisMonth(), 2 - i));
  if (!months.includes(month)) months.unshift(month);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-stone-900">White Space</h2>
          <p className="text-sm text-stone-500 mt-0.5">Compare each category&apos;s ALDI range with the month&apos;s in-store themes and find the gaps.</p>
        </div>
        <label className="flex flex-col gap-1 text-xs font-medium text-stone-600">
          Range month
          <select value={month} onChange={(e) => onNavigate({ month: e.target.value, report: null, step: null })}
                  className="h-10 px-3 border border-stone-300 rounded-xl bg-white text-sm font-semibold text-stone-900 min-w-[18rem]">
            {months.map((m) => <option key={m} value={m}>{monthLabel(m)} range · planning {monthLabel(shiftMonth(m, 11))}</option>)}
          </select>
        </label>
      </div>

      {error && <div className="bg-rose-50 border border-rose-200 text-rose-800 text-sm rounded-xl px-4 py-3">{error}</div>}

      <section className="bg-white border border-stone-200 rounded-2xl p-5 space-y-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-sm font-bold text-stone-900">Shared inputs for {monthLabel(month)}</h3>
          <span className="text-xs text-stone-500">Used by all three category reports</span>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <div className="border border-stone-200 rounded-xl p-3.5 space-y-1">
            <div className="flex items-center gap-1.5 text-sm font-bold">
              <span className={clsx("w-4 h-4 rounded-full text-[10px] text-white flex items-center justify-center", data?.analysis ? "bg-emerald-600" : "bg-stone-300")}>✓</span>
              In-store analysis
            </div>
            {!data ? <p className="text-xs text-stone-500">Loading…</p> : data.analysis ? (
              <p className="text-xs text-stone-700">{data.analysis.label}{data.analysis.is_default && <span className="text-stone-500"> · default</span>}</p>
            ) : (
              <p className="text-xs text-rose-700">No in-store analysis yet. Run one on the In-store trends tab.</p>
            )}
            {changing ? (
              <select autoFocus defaultValue="" onChange={(e) => e.target.value && pickAnalysis(e.target.value)}
                      onBlur={() => setChanging(false)}
                      className="w-full text-xs border border-stone-300 rounded-lg px-2 py-1.5 bg-white">
                <option value="" disabled>{analyses ? "Choose an analysis…" : "Loading…"}</option>
                <option value="default">Default: each retailer&apos;s analysis for the month, combined</option>
                <option value="combined">All retailer analyses for the month, combined</option>
                {(analyses ?? []).map((a) => <option key={`${a.report_id}:${a.generation}`} value={`${a.report_id}:${a.generation}`}>{a.label}</option>)}
              </select>
            ) : (
              <button type="button" onClick={openChange} className="text-xs font-semibold text-blue-700 hover:underline">Change analysis</button>
            )}
          </div>
          <TrendBibleBox month={month} tb={data?.trend_bible ?? null} onChange={load} />
          <div className="border border-stone-200 rounded-xl p-3.5 space-y-1">
            <div className="text-sm font-bold">Market</div>
            <p className="text-xs text-stone-700">US. Searches look at what sells now, steered by the Trend Bible when there is one, as inspiration for the range 11 months out.</p>
          </div>
        </div>
      </section>

      <section className="space-y-2.5">
        <h3 className="text-sm font-bold text-stone-900">Category reports</h3>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          {(data?.reports ?? []).map((r) => <ReportCard key={r.id} r={r} onOpen={(step) => onNavigate({ report: r.id, step })} />)}
          {!data && !error && <p className="text-sm text-stone-500">Loading…</p>}
        </div>
      </section>
      <p className="text-xs text-stone-500">The In-store trends tab stays exactly as it is; it still feeds the Category Captain report. White Space compares against the analysis chosen above.</p>
    </div>
  );
}

function ReportCard({ r, onOpen }: { r: ReportSummary; onOpen: (step: number) => void }) {
  const c = r.coverage_counts;
  const rangeDone = !!r.range_checked_at && r.item_count > 0;
  const gapsDone = !!r.gaps_approved_at;
  const steps: { label: string; detail: string; state: "done" | "now" | "todo" }[] = [
    { label: "ALDI range",
      detail: r.range_status === "extracting" ? "Reading the upload…" : r.item_count ? `${r.item_count} products${rangeDone ? " · checked" : " · check the table"}` : "Upload the range slide or images",
      state: rangeDone ? "done" : "now" },
    { label: gapsDone ? "Gaps approved" : "Approve gaps",
      detail: ["queued", "running"].includes(r.coverage_status) ? "Checking themes…"
        : r.coverage_status === "ready" ? `${c.gap} gaps, ${c.thin} thin${gapsDone ? "" : " · review them"}` : r.coverage_status === "failed" ? "Check failed: try again" : "",
      state: gapsDone ? "done" : rangeDone ? "now" : "todo" },
    { label: "White space",
      detail: r.ws_running ? "Searching…" : r.ws_rounds ? `${r.ws_rounds} round${r.ws_rounds === 1 ? "" : "s"} · ${r.ws_picks} products` : gapsDone ? "Ready to search" : "Runs after gaps are approved",
      state: r.ws_rounds ? "done" : gapsDone ? "now" : "todo" },
  ];
  const badge = r.ws_picks ? ["Results ready", "bg-emerald-100 text-emerald-900"] : gapsDone ? ["Gaps approved", "bg-emerald-100 text-emerald-900"]
    : rangeDone || r.item_count ? ["Needs you", "bg-amber-100 text-amber-900"] : ["Not started", "bg-stone-100 text-stone-700"];
  const cta = gapsDone ? [r.ws_rounds ? "Open white-space board" : "Find white-space products", 3] : rangeDone ? ["Review gaps", 2] : r.item_count || r.range_status === "extracting" ? ["Check the range", 1] : ["Upload ALDI range", 1];
  return (
    <div className="bg-white border border-stone-200 rounded-2xl p-5 flex flex-col gap-4">
      <div className="flex items-center justify-between gap-2">
        <h4 className="text-lg font-bold text-stone-900">{r.label}</h4>
        <span className={clsx("px-2.5 py-0.5 rounded-full text-xs font-semibold", badge[1])}>{badge[0]}</span>
      </div>
      <ol className="space-y-2.5">
        {steps.map((s, i) => (
          <li key={s.label} className="flex gap-2.5 items-start">
            <StepDot state={s.state} n={i + 1} />
            <span className="flex flex-col">
              <span className={clsx("text-sm", s.state === "todo" ? "text-stone-500 font-medium" : "text-stone-900 font-semibold")}>{s.label}</span>
              {s.detail && <span className="text-xs text-stone-500">{s.detail}</span>}
            </span>
          </li>
        ))}
      </ol>
      <button type="button" onClick={() => onOpen(cta[1] as number)}
              className={clsx("h-11 rounded-xl text-sm font-bold transition-colors",
                r.item_count || rangeDone ? "bg-stone-900 text-white hover:bg-stone-700" : "border border-stone-300 bg-white text-stone-900 hover:bg-stone-50")}>
        {cta[0]}
      </button>
    </div>
  );
}

// ── Report: steps ─────────────────────────────────────────────────────────────

function ReportView({ reportId, step, onNavigate }: {
  reportId: number; step: number | null;
  onNavigate: (p: { month?: string | null; report?: number | null; step?: number | null }) => void;
}) {
  const [d, setD] = useState<ReportDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try { setD(await api(`${WS}/reports/${reportId}`)); setError(null); }
    catch (e) { setError(e instanceof Error ? e.message : "Could not load"); }
  }, [reportId]);
  useEffect(() => { load(); }, [load]);
  const busy = !!d && (d.range_status === "extracting" || ["queued", "running"].includes(d.coverage_status));
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [busy, load]);

  if (!d) return <p className="text-sm text-stone-500">{error ?? "Loading…"}</p>;
  const rangeDone = !!d.range_checked_at && d.item_count > 0;
  const current = step ?? (rangeDone ? 2 : 1);
  const stepState = (n: number): "done" | "now" | "todo" =>
    n === current ? "now" : n === 1 ? (rangeDone ? "done" : "todo") : n === 2 ? (d.gaps_approved_at ? "done" : "todo") : "todo";
  const stepLabels = ["ALDI range", "Find gaps", "White space"];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <button type="button" onClick={() => onNavigate({ report: null, step: null, month: d.month })} className="text-sm text-blue-700 hover:underline">
            ← {monthLabel(d.month)} · all category reports
          </button>
          <h2 className="text-xl font-bold text-stone-900 mt-1">{d.label} · {monthLabel(d.month)}</h2>
        </div>
        <span className="text-sm text-stone-500">Planning the {monthLabel(shiftMonth(d.month, 11))} range</span>
      </div>

      <ol className="grid grid-cols-1 sm:grid-cols-3 gap-2" aria-label="Steps">
        {stepLabels.map((label, i) => {
          const n = i + 1;
          const s = stepState(n);
          const disabled = n === 2 ? !rangeDone && d.coverage_status === "none" : n === 3 ? !d.gaps_approved_at : false;
          return (
            <li key={label}>
              <button type="button" disabled={disabled} onClick={() => onNavigate({ report: d.id, step: n })}
                      className={clsx("w-full flex items-center gap-2.5 px-4 py-3 rounded-xl text-left text-sm transition-colors",
                        n === current ? "bg-stone-900 text-white font-bold" : s === "done" ? "bg-white border border-emerald-300 font-semibold"
                          : "bg-white border border-stone-200 text-stone-500 font-semibold", disabled && "opacity-60 cursor-not-allowed")}>
                <span className={clsx("w-6 h-6 rounded-full flex items-center justify-center text-xs font-extrabold",
                  n === current ? "bg-amber-300 text-stone-900" : s === "done" ? "bg-emerald-600 text-white" : "border border-stone-300")}>
                  {s === "done" && n !== current ? "✓" : n}
                </span>
                {label}{n === 1 && d.item_count ? ` · ${d.item_count} products` : ""}
              </button>
            </li>
          );
        })}
      </ol>

      {error && <div className="bg-rose-50 border border-rose-200 text-rose-800 text-sm rounded-xl px-4 py-3">{error}</div>}
      {current === 1 && <RangeStep d={d} setD={setD} reload={load} onNext={() => onNavigate({ report: d.id, step: 2 })} />}
      {current === 2 && <GapsStep d={d} setD={setD} onBackToRange={() => onNavigate({ report: d.id, step: 1 })} />}
      {current === 3 && (d.gaps_approved_at
        ? <BoardStep reportId={d.id} />
        : <div className="bg-white border border-stone-200 rounded-2xl p-6 text-sm text-stone-600">Approve the gaps in step 2 first.</div>)}
    </div>
  );
}

// One colour per retailer, the same everywhere it appears, so a retailer is
// easy to spot down the table.
const RETAILER_COLOURS = [
  "bg-sky-100 text-sky-900", "bg-amber-100 text-amber-900", "bg-emerald-100 text-emerald-900",
  "bg-rose-100 text-rose-900", "bg-violet-100 text-violet-900", "bg-teal-100 text-teal-900",
  "bg-orange-100 text-orange-900", "bg-lime-100 text-lime-900", "bg-fuchsia-100 text-fuchsia-900",
  "bg-indigo-100 text-indigo-900",
];
function retailerColour(name: string): string {
  let h = 0;
  for (const ch of name.toLowerCase()) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return RETAILER_COLOURS[h % RETAILER_COLOURS.length];
}

// "Seen at" line for a theme: the retailers as coloured pills, and for the
// month's combined retailer analyses how many of them showed it.
function SeenAt({ retailers, count, total }: { retailers?: { name: string; count: number }[]; count?: number; total?: number | null }) {
  if (!retailers || !retailers.length) return null;
  const many = retailers.length > 1;
  const shown = retailers.slice(0, 6);
  return (
    <div className="flex flex-wrap items-center gap-1 mt-1">
      <span className={clsx("text-xs", count != null && count >= 2 ? "text-stone-800 font-semibold" : "text-stone-500")}>
        {count != null && total ? `Seen at ${count} of ${total} retailers` : "Seen at"}
      </span>
      {shown.map((x) => (
        <span key={x.name} className={clsx("px-2 py-0.5 rounded-full text-[11px] font-semibold", retailerColour(x.name))}
              title={x.count ? `${x.count} example photo${x.count === 1 ? "" : "s"} from ${x.name}` : x.name}>
          {x.name}{many && x.count ? ` · ${x.count}` : ""}
        </span>
      ))}
      {retailers.length > shown.length && <span className="text-[11px] text-stone-500">+{retailers.length - shown.length} more</span>}
    </div>
  );
}

// ── Step 1: ALDI range ────────────────────────────────────────────────────────

function Thumb({ upload, bbox, size = "w-11 h-11", title }: { upload?: Upload; bbox?: number[] | null; size?: string; title?: string }) {
  if (!upload) return <span className={clsx("block rounded-md bg-stone-100", size)} title={title} />;
  const src = `${API_BASE}${upload.image_url}`;
  if (!bbox) return <span className={clsx("block rounded-md bg-stone-100 bg-cover bg-center", size)} title={title} style={{ backgroundImage: `url(${src})` }} />;
  const [x, y, w, h] = bbox;
  return (
    <span className={clsx("block rounded-md bg-stone-100 bg-no-repeat", size)} title={title ?? "Cropped from the upload"}
          style={{
            backgroundImage: `url(${src})`,
            backgroundSize: `${100 / w}% ${100 / h}%`,
            backgroundPosition: `${w >= 1 ? 0 : (x / (1 - w)) * 100}% ${h >= 1 ? 0 : (y / (1 - h)) * 100}%`,
          }} />
  );
}

function RangeStep({ d, setD, reload, onNext }: { d: ReportDetail; setD: (d: ReportDetail) => void; reload: () => Promise<void>; onNext: () => void }) {
  const [rows, setRows] = useState<Item[]>(() => withKeys(d.items));
  const [saving, setSaving] = useState<"idle" | "saving" | "saved">("idle");
  const [uploading, setUploading] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<number | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const replaceRef = useRef(false);
  const extracting = d.range_status === "extracting";
  const dirty = useRef(false);

  // New products arrive from the worker: take the server's table when idle.
  const serverSig = `${d.range_status}:${d.items.length}:${d.items.map((i) => i.id).join(",")}`;
  useEffect(() => { if (!dirty.current) setRows(withKeys(d.items)); }, [serverSig]); // eslint-disable-line react-hooks/exhaustive-deps

  useDebounced(async () => {
    if (!dirty.current) return;
    setSaving("saving");
    try {
      const body = rows.map(({ _key, ...r }) => r); // eslint-disable-line @typescript-eslint/no-unused-vars
      const out: ReportDetail = await api(`${WS}/reports/${d.id}/items`, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      dirty.current = false;
      setRows((cur) => cur.map((r, i) => (r.id == null && out.items[i] ? { ...r, id: out.items[i].id } : r)));
      setD({ ...out, items: out.items });
      setSaving("saved");
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not save");
      setSaving("idle");
    }
  }, 800, [rows]);

  const edit = (key: string, field: string, value: string) => {
    dirty.current = true;
    setRows((cur) => cur.map((r) => (r._key === key ? { ...r, [field]: value } : r)));
  };
  const remove = (key: string) => { dirty.current = true; setRows((cur) => cur.filter((r) => r._key !== key)); };
  const add = () => {
    dirty.current = true;
    setRows((cur) => [...cur, { name: "", type: "", material: "", colour: "", pattern: "", theme: "", _key: `n${++keySeq}` }]);
  };

  async function upload(files: FileList | null) {
    if (!files || !files.length) return;
    setUploading(true); setErr(null);
    const fd = new FormData();
    Array.from(files).forEach((f) => fd.append("files", f));
    fd.append("replace", replaceRef.current ? "true" : "false");
    try {
      const out: ReportDetail = await api(`${WS}/reports/${d.id}/uploads`, { method: "POST", body: fd });
      dirty.current = false;
      setD(out);
    } catch (e) { setErr(e instanceof Error ? e.message : "Upload failed"); }
    finally { setUploading(false); if (fileRef.current) fileRef.current.value = ""; }
  }
  function pick(replace: boolean) { replaceRef.current = replace; fileRef.current?.click(); }

  async function rename(u: Upload, name: string) {
    setRenaming(null);
    if (!name.trim() || name === u.display_name) return;
    await api(`${WS}/uploads/${u.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ display_name: name }) })
      .catch(() => null);
    reload();
  }
  async function delUpload(u: Upload) {
    if (!confirm(`Remove ${u.display_name} and the products read from it?`)) return;
    try { dirty.current = false; setD(await api(`${WS}/uploads/${u.id}`, { method: "DELETE" })); }
    catch (e) { setErr(e instanceof Error ? e.message : "Could not remove"); }
  }
  async function confirmRange() {
    setConfirming(true); setErr(null);
    try { setD(await api(`${WS}/reports/${d.id}/range/confirm`, { method: "POST" })); onNext(); }
    catch (e) { setErr(e instanceof Error ? e.message : "Could not start the check"); }
    finally { setConfirming(false); }
  }

  const uploadsById = new Map(d.uploads.map((u) => [u.id, u]));
  const hasRows = rows.some((r) => r.name.trim());

  return (
    <div className="space-y-4">
      <input ref={fileRef} type="file" multiple accept=".png,.jpg,.jpeg,.webp,.heic,.heif,.pdf" className="hidden"
             onChange={(e) => upload(e.target.files)} aria-label="Upload ALDI range" />

      {d.uploads.length === 0 ? (
        <button type="button" onClick={() => pick(false)} disabled={uploading}
                onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); replaceRef.current = false; upload(e.dataTransfer.files); }}
                className="w-full border-2 border-dashed border-stone-300 rounded-2xl p-10 text-center bg-white hover:border-stone-500 transition-colors">
          <div className="text-base font-bold text-stone-900">{uploading ? "Uploading…" : `Upload the ALDI ${d.label} range for ${monthLabel(d.month)}`}</div>
          <div className="text-sm text-stone-500 mt-1">The range slide, or individual product images · PNG, JPEG, PDF · 20 MB each · drop files here or click</div>
        </button>
      ) : (
        <div className="bg-white border border-stone-200 rounded-2xl p-4 space-y-3">
          {d.uploads.map((u) => (
            <div key={u.id} className="flex flex-wrap items-center gap-3">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={`${API_BASE}${u.image_url}`} alt="" className="w-24 h-16 object-cover rounded-lg bg-stone-100" />
              <div className="flex-1 min-w-[14rem]">
                {renaming === u.id ? (
                  <input autoFocus defaultValue={u.display_name} aria-label="Image name"
                         onBlur={(e) => rename(u, e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") rename(u, (e.target as HTMLInputElement).value); if (e.key === "Escape") setRenaming(null); }}
                         className="w-full text-sm border border-stone-300 rounded-lg px-2 py-1" />
                ) : <div className="text-sm font-semibold text-stone-900">{u.display_name}</div>}
                <div className={clsx("text-xs", u.status === "failed" ? "text-rose-700" : "text-stone-500")}>
                  {u.status === "pending" ? "Reading products…" : u.status === "failed" ? `Couldn't read this image: ${u.error ?? ""}` : `${d.items.filter((i) => i.upload_id === u.id).length} products read`}
                </div>
              </div>
              <button type="button" onClick={() => setRenaming(u.id)} className="h-9 px-3 rounded-lg border border-stone-300 text-sm hover:bg-stone-50">Rename</button>
              <button type="button" onClick={() => delUpload(u)} disabled={extracting} className="h-9 px-3 rounded-lg border border-stone-300 text-sm hover:bg-rose-50 disabled:opacity-50">Remove</button>
            </div>
          ))}
          <div className="flex flex-wrap gap-2 pt-1">
            <button type="button" onClick={() => pick(false)} disabled={uploading || extracting} className="h-9 px-3 rounded-lg border border-stone-300 text-sm font-medium hover:bg-stone-50 disabled:opacity-50">Add images</button>
            <button type="button" onClick={() => { if (confirm("Replace every image and the whole table?")) pick(true); }} disabled={uploading || extracting}
                    className="h-9 px-3 rounded-lg border border-stone-300 text-sm font-medium hover:bg-stone-50 disabled:opacity-50">Replace all</button>
          </div>
        </div>
      )}

      {err && <div className="bg-rose-50 border border-rose-200 text-rose-800 text-sm rounded-xl px-4 py-3">{err}</div>}
      {d.range_error && <div className="bg-rose-50 border border-rose-200 text-rose-800 text-sm rounded-xl px-4 py-3">{d.range_error}</div>}
      {extracting && (
        <div className="bg-amber-50 border border-amber-200 rounded-xl px-4 py-3 text-sm text-amber-900 flex items-center gap-2">
          <span className="inline-block w-2.5 h-2.5 rounded-full bg-amber-500 animate-pulse" /> Reading the products off your upload. This takes about a minute.
        </div>
      )}

      {(rows.length > 0 || d.uploads.length > 0) && !extracting && (
        <>
          <div className="bg-amber-50 border border-amber-200 rounded-xl px-4 py-3 text-sm text-stone-700">
            <strong className="text-stone-900">Check this table before finding gaps.</strong> It was read from images, so small details can be wrong, and every later step depends on it. Click any cell to fix it.
          </div>
          <div className="bg-white border border-stone-200 rounded-2xl overflow-x-auto">
            <table className="w-full text-sm min-w-[880px]">
              <thead>
                <tr className="bg-stone-100 text-left">
                  <th scope="col" className="px-3 py-2.5 font-semibold w-16">Image</th>
                  {FIELDS.map((f) => <th key={f.key} scope="col" className="px-3 py-2.5 font-semibold">{f.label}</th>)}
                  <th scope="col" className="w-10"><span className="sr-only">Remove</span></th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r._key} className="border-t border-stone-100">
                    <td className="px-3 py-2"><Thumb upload={r.upload_id ? uploadsById.get(r.upload_id) : undefined} bbox={r.bbox} /></td>
                    {FIELDS.map((f) => (
                      <td key={f.key} className="px-1.5 py-1.5">
                        <input value={r[f.key]} onChange={(e) => edit(r._key, f.key, e.target.value)} aria-label={f.label}
                               className={clsx("w-full px-1.5 py-1 rounded-md border border-transparent hover:border-stone-200 focus:border-stone-400 focus:outline-none",
                                 f.key === "name" && "font-semibold min-w-[13rem]")} />
                      </td>
                    ))}
                    <td className="pr-2"><button type="button" onClick={() => remove(r._key)} aria-label={`Remove ${r.name || "row"}`} className="text-stone-500 hover:text-rose-700 text-lg px-1">×</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="px-3 py-2.5 border-t border-stone-100">
              <button type="button" onClick={add} className="text-sm font-semibold text-blue-700 hover:underline">+ Add a product</button>
            </div>
          </div>
          <div className="flex flex-wrap items-center justify-end gap-3">
            <span className="text-xs text-stone-500">{saving === "saving" ? "Saving…" : saving === "saved" ? "Saved" : "Changes save automatically"}</span>
            <button type="button" onClick={confirmRange} disabled={!hasRows || confirming || saving === "saving"}
                    className="h-12 px-6 rounded-xl bg-stone-900 text-white text-base font-bold hover:bg-stone-700 disabled:opacity-50">
              {confirming ? "Starting…" : "Looks right → Find gaps"}
            </button>
          </div>
        </>
      )}
    </div>
  );
}

// ── Step 2: coverage check ────────────────────────────────────────────────────

function GapsStep({ d, setD, onBackToRange }: { d: ReportDetail; setD: (d: ReportDetail) => void; onBackToRange: () => void }) {
  const uploadsById = new Map(d.uploads.map((u) => [u.id, u]));
  const itemsById = new Map(d.items.filter((i) => i.id != null).map((i) => [i.id as number, i]));
  const [rows, setRows] = useState<CoverageRow[]>(d.coverage);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState<number | null>(null);
  const dirty = useRef(false);
  const running = ["queued", "running"].includes(d.coverage_status);
  const sig = `${d.coverage_status}:${d.coverage_analysis?.checked_at ?? ""}`;
  useEffect(() => { if (!dirty.current) setRows(d.coverage); }, [sig]); // eslint-disable-line react-hooks/exhaustive-deps

  useDebounced(async () => {
    if (!dirty.current) return;
    try {
      const out: ReportDetail = await api(`${WS}/reports/${d.id}/coverage`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(rows.map((r) => ({ trend_id: r.trend_id, result: r.result, gap_kind: r.gap_kind, search_ideas: r.search_ideas, on: r.on }))),
      });
      dirty.current = false;
      setD(out);
    } catch (e) { setErr(e instanceof Error ? e.message : "Could not save"); }
  }, 600, [rows]);

  const change = (id: number, patch: Partial<CoverageRow>) => {
    dirty.current = true;
    setRows((cur) => cur.map((r) => (r.trend_id === id ? { ...r, ...patch } : r)));
  };
  async function rerun() {
    if (!confirm("Re-check every theme? Your edits to this list will be replaced.")) return;
    setBusy(true); setErr(null);
    try { dirty.current = false; setD(await api(`${WS}/reports/${d.id}/coverage/run`, { method: "POST" })); }
    catch (e) { setErr(e instanceof Error ? e.message : "Could not start"); }
    finally { setBusy(false); }
  }
  async function approve() {
    setBusy(true); setErr(null);
    try { setD(await api(`${WS}/reports/${d.id}/coverage/approve`, { method: "POST" })); }
    catch (e) { setErr(e instanceof Error ? e.message : "Could not approve"); }
    finally { setBusy(false); }
  }

  if (running) {
    return (
      <div className="rounded-2xl border border-amber-200 bg-amber-50 p-5 space-y-2">
        <h3 className="text-base font-bold text-stone-900">Checking the in-store themes against your {d.label} range…</h3>
        <p className="text-sm text-stone-700">Comparing {d.coverage_analysis?.trend_count ?? "the"} themes from {d.coverage_analysis?.label ?? "the month's analysis"} with {d.item_count} ALDI products. This takes about a minute.</p>
        <div className="h-2 rounded-full bg-amber-200 overflow-hidden"><div className="h-full w-1/3 rounded-full bg-amber-600 animate-pulse" /></div>
      </div>
    );
  }
  if (d.coverage_status === "failed" || d.coverage_status === "none") {
    return (
      <div className="bg-white border border-stone-200 rounded-2xl p-5 space-y-3">
        <p className="text-sm text-stone-700">{d.coverage_status === "failed" ? `The check failed: ${d.coverage_error ?? "unknown error"}` : "The coverage check hasn't run yet."}</p>
        {err && <p className="text-sm text-rose-700">{err}</p>}
        <div className="flex gap-2">
          <button type="button" onClick={onBackToRange} className="h-10 px-4 rounded-xl border border-stone-300 text-sm font-semibold">Back to the range</button>
          <button type="button" onClick={rerun} disabled={busy || d.item_count === 0} className="h-10 px-4 rounded-xl bg-stone-900 text-white text-sm font-bold disabled:opacity-50">Run the check</button>
        </div>
      </div>
    );
  }

  const count = (k: string) => rows.filter((r) => r.result === k).length;
  const on = rows.filter((r) => r.on);
  const changedSince = !!(d.coverage_analysis?.checked_at && d.range_checked_at && d.range_checked_at > d.coverage_analysis.checked_at);
  const analysisChanged = d.analysis && d.coverage_analysis &&
    (d.analysis.report_id !== d.coverage_analysis.report_id || d.analysis.generation !== d.coverage_analysis.generation
      || (d.analysis.set_keys ?? "") !== (d.coverage_analysis.set_keys ?? ""));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h3 className="text-lg font-bold text-stone-900">{rows.length} in-store themes checked against your range</h3>
          <p className="text-sm text-stone-600 mt-0.5">
            {count("covered")} covered · {count("thin")} thin · {count("gap")} gaps · {count("no_fit")} don&apos;t fit {d.label}. Change any result, edit the search ideas, or switch a theme off.
          </p>
          {d.coverage_analysis && <p className="text-xs text-stone-500 mt-0.5">Compared with: {d.coverage_analysis.label}</p>}
        </div>
        <div className="flex gap-1.5 text-xs">
          {(["covered", "thin", "gap"] as const).map((k) => <span key={k} className={clsx("px-2.5 py-1 rounded-full font-semibold", RESULT_STYLE[k])}>{RESULT_LABEL[k]} {count(k)}</span>)}
        </div>
      </div>

      {(changedSince || analysisChanged) && (
        <div className="bg-amber-50 border border-amber-200 rounded-xl px-4 py-3 text-sm text-stone-700 flex flex-wrap items-center justify-between gap-2">
          <span>{analysisChanged ? "The month's in-store analysis has changed since this check." : "The ALDI range changed since this check."}</span>
          <button type="button" onClick={rerun} disabled={busy} className="font-semibold text-blue-700 hover:underline">Re-check gaps</button>
        </div>
      )}
      {d.gaps_approved_at && (
        <div className="bg-emerald-50 border border-emerald-200 rounded-xl px-4 py-3 text-sm text-emerald-900">
          Approved {new Date(d.gaps_approved_at + "Z").toLocaleString()}. Step 3 searches these themes. Editing the list clears the approval.
        </div>
      )}

      <div className="bg-white border border-stone-200 rounded-2xl overflow-x-auto">
        <table className="w-full text-sm min-w-[960px]">
          <thead>
            <tr className="bg-stone-100 text-left">
              <th scope="col" className="px-3 py-2.5 font-semibold w-16">Search</th>
              <th scope="col" className="px-3 py-2.5 font-semibold">In-store theme</th>
              <th scope="col" className="px-3 py-2.5 font-semibold">In your ALDI range</th>
              <th scope="col" className="px-3 py-2.5 font-semibold w-36">Result</th>
              <th scope="col" className="px-3 py-2.5 font-semibold w-52">Kind of gap</th>
              <th scope="col" className="px-3 py-2.5 font-semibold">Search ideas (editable)</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.trend_id} className={clsx("border-t border-stone-100 align-top", !r.on && "bg-stone-50")}>
                <td className="px-3 py-3">
                  <input type="checkbox" checked={r.on} onChange={(e) => change(r.trend_id, { on: e.target.checked })}
                         aria-label={`Search ${r.theme}`} className="w-[18px] h-[18px]" />
                </td>
                <td className={clsx("px-3 py-3", !r.on && "opacity-70")}>
                  <div className="font-semibold text-stone-900">{r.theme}</div>
                  <div className="text-xs text-stone-500">{r.theme_type ?? "theme"} · {r.item_count} items in store</div>
                  <SeenAt retailers={r.retailers} count={r.retailer_count} total={d.retailer_total} />
                  {r.reason && <div className="text-xs text-stone-500 mt-1 italic">{r.reason}</div>}
                </td>
                <td className={clsx("px-3 py-3 text-stone-700", !r.on && "opacity-70")}>
                  {(() => {
                    const matched = (r.aldi_item_ids ?? []).map((id) => itemsById.get(id)).filter((x): x is NonNullable<typeof x> => !!x);
                    if (!matched.length) return r.aldi_match;
                    return (
                      <div className="flex flex-wrap gap-2">
                        {matched.map((it) => (
                          <figure key={it.id} className="w-20">
                            <Thumb upload={it.upload_id ? uploadsById.get(it.upload_id) : undefined} bbox={it.bbox} size="w-20 h-20" title={it.name} />
                            <figcaption className="text-[11px] leading-tight text-stone-700 mt-1 line-clamp-2">{it.name}</figcaption>
                          </figure>
                        ))}
                      </div>
                    );
                  })()}
                </td>
                <td className="px-3 py-3">
                  <select value={r.result} aria-label={`Result for ${r.theme}`}
                          onChange={(e) => {
                            const v = e.target.value as CoverageRow["result"];
                            change(r.trend_id, { result: v, on: v === "thin" || v === "gap",
                              gap_kind: v === "thin" ? "thin_season" : v === "gap" ? (r.gap_kind && r.gap_kind !== "thin_season" ? r.gap_kind : "missing_theme") : "" });
                          }}
                          className={clsx("rounded-full px-2.5 py-1 text-xs font-bold border-0", RESULT_STYLE[r.result])}>
                    {Object.entries(RESULT_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                  </select>
                </td>
                <td className="px-3 py-3">
                  {r.result === "thin" || r.result === "gap" ? (
                    <select value={r.gap_kind} onChange={(e) => change(r.trend_id, { gap_kind: e.target.value })} aria-label={`Kind of gap for ${r.theme}`}
                            className="w-full text-sm border border-stone-200 rounded-lg px-2 py-1 bg-white">
                      {Object.entries(KIND_LABEL).filter(([k]) => k).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                    </select>
                  ) : <span className="text-stone-400">—</span>}
                </td>
                <td className="px-3 py-3">
                  <div className="flex flex-wrap gap-1.5">
                    {r.search_ideas.map((idea, i) => (
                      <span key={`${idea}-${i}`} className="inline-flex items-center gap-1 pl-2 pr-1 py-0.5 rounded-md bg-stone-100 border border-stone-200 text-xs">
                        {idea}
                        <button type="button" aria-label={`Remove idea ${idea}`} onClick={() => change(r.trend_id, { search_ideas: r.search_ideas.filter((_, j) => j !== i) })}
                                className="text-stone-500 hover:text-rose-700 px-0.5">×</button>
                      </span>
                    ))}
                    {adding === r.trend_id ? (
                      <input autoFocus placeholder="Type an idea, press Enter" aria-label="New search idea"
                             onKeyDown={(e) => {
                               const v = (e.target as HTMLInputElement).value.trim();
                               if (e.key === "Enter" && v) { change(r.trend_id, { search_ideas: [...r.search_ideas, v], on: true }); (e.target as HTMLInputElement).value = ""; }
                               if (e.key === "Escape") setAdding(null);
                             }}
                             onBlur={() => setAdding(null)} className="text-xs border border-stone-300 rounded-md px-2 py-0.5 w-48" />
                    ) : (
                      <button type="button" onClick={() => setAdding(r.trend_id)} className="text-xs font-semibold text-blue-700 hover:underline px-1">+ idea</button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {err && <div className="bg-rose-50 border border-rose-200 text-rose-800 text-sm rounded-xl px-4 py-3">{err}</div>}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <span className="text-sm text-stone-600">Approving marks <strong className="text-stone-900">{on.length} theme{on.length === 1 ? "" : "s"}</strong> for the white-space search in step 3.</span>
        <span className="flex gap-2">
          <button type="button" onClick={rerun} disabled={busy} className="h-12 px-4 rounded-xl border border-stone-300 bg-white text-sm font-semibold hover:bg-stone-50 disabled:opacity-50">Re-check gaps</button>
          <button type="button" onClick={approve} disabled={busy || on.length === 0 || !!d.gaps_approved_at}
                  className="h-12 px-6 rounded-xl bg-stone-900 text-white text-base font-bold hover:bg-stone-700 disabled:opacity-50">
            {d.gaps_approved_at ? "Approved" : `Approve ${on.length} theme${on.length === 1 ? "" : "s"}`}
          </button>
        </span>
      </div>
    </div>
  );
}

// ── Trend Bible (optional) ───────────────────────────────────────────────────

function TrendBibleBox({ month, tb, onChange }: { month: string; tb: TrendBible | null; onChange: () => void }) {
  const ref = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  async function upload(files: FileList | null) {
    if (!files?.[0]) return;
    setBusy(true); setErr(null);
    const fd = new FormData();
    fd.append("file", files[0]);
    try { await api(`${WS}/months/${month}/trend-bible`, { method: "POST", body: fd }); onChange(); }
    catch (e) { setErr(e instanceof Error ? e.message : "Upload failed"); }
    finally { setBusy(false); if (ref.current) ref.current.value = ""; }
  }
  async function remove() {
    if (!tb || !confirm(`Remove ${tb.name}? Searches will run without it.`)) return;
    await api(`${WS}/trend-bibles/${tb.id}`, { method: "DELETE" }).catch(() => null);
    onChange();
  }
  return (
    <div className="border border-stone-200 rounded-xl p-3.5 space-y-1">
      <input ref={ref} type="file" accept=".pdf,.png,.jpg,.jpeg,.webp" className="hidden" onChange={(e) => upload(e.target.files)} aria-label="Upload Trend Bible" />
      <div className="flex items-center gap-1.5 text-sm font-bold">
        <span className={clsx("w-4 h-4 rounded-full text-[10px] text-white flex items-center justify-center", tb?.status === "done" ? "bg-emerald-600" : "bg-stone-300")}>✓</span>
        Trend Bible <span className="font-normal text-xs text-stone-500">(optional)</span>
      </div>
      {!tb ? (
        <p className="text-xs text-stone-600">Not needed to search. Add the season&apos;s forecast to steer the searches.</p>
      ) : (
        <p className={clsx("text-xs", tb.status === "failed" ? "text-rose-700" : "text-stone-700")}>
          {tb.name} · {tb.status === "pending" ? "reading…" : tb.status === "failed" ? `couldn't read it: ${tb.error ?? ""}` : "read"}
        </p>
      )}
      {err && <p className="text-xs text-rose-700">{err}</p>}
      <div className="flex flex-wrap gap-3">
        <button type="button" disabled={busy} onClick={() => ref.current?.click()} className="text-xs font-semibold text-blue-700 hover:underline disabled:opacity-50">
          {busy ? "Uploading…" : tb ? "Replace" : "Upload PDF"}
        </button>
        {tb && <button type="button" onClick={remove} className="text-xs font-semibold text-stone-600 hover:underline">Remove</button>}
        {tb?.notes && <button type="button" onClick={() => setOpen((v) => !v)} className="text-xs font-semibold text-stone-600 hover:underline">{open ? "Hide directions" : "Show directions"}</button>}
      </div>
      {open && tb?.notes && <p className="text-xs text-stone-700 whitespace-pre-line bg-stone-50 rounded-lg p-2 mt-1">{tb.notes}</p>}
    </div>
  );
}

// ── Step 3: white-space board ─────────────────────────────────────────────────

interface WsRec {
  id: number; trend_id: number; kind: "pick" | "near_miss"; position: number; product_name: string; retailer: string | null;
  url: string; price_usd: number | null; thumbnail_url: string | null; variation_of: string | null; changed: string | null;
  change_note: string | null; new_type: boolean; how_it_matches: string | null; demand_evidence: string | null; fails: string | null;
  feedback: { id: number; verdict: string; note: string | null } | null;
}
interface ThemeProgress { trend_id: number; name: string; state: string; queries?: number; queries_done?: number; found?: number; to_verify?: number; checked?: number; picks?: number; error?: string }
interface WsRunOut {
  id: number; round: number; status: string; progress: { themes?: ThemeProgress[] }; cost_usd: number; searches: number; fetches: number;
  error: string | null; created_at: string | null; started_at: string | null; finished_at: string | null; recs: WsRec[];
}
interface ExamplePhoto { crop: string; full: string; retailer: string | null }
interface Board {
  report_id: number; label: string; month: string; team: string;
  teams: { key: string; label: string; families: string[] }[];
  themes: (CoverageRow & { examples: string[]; example_photos?: ExamplePhoto[] })[]; runs: WsRunOut[]; retailer_total?: number | null;
}
const STATE_LABEL: Record<string, string> = {
  queued: "Waiting", planning: "Writing searches", searching: "Searching retailers", checking: "Checking product pages",
  choosing: "Picking the best 5", done: "Done", failed: "Failed", cancelled: "Cancelled",
};

function imgSrc(u: string | null): string | null {
  if (!u) return null;
  return u.startsWith("/") ? `${API_BASE}${u}` : u;
}

function BoardStep({ reportId }: { reportId: number }) {
  const [team, setTeam] = useState<string | null>(null);
  const [b, setB] = useState<Board | null>(null);
  const [view, setView] = useState<number | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  // Near misses start open (2026-12-09); this records the ones the user closed.
  const [closedMisses, setClosedMisses] = useState<Record<number, boolean>>({});
  const [viewer, setViewer] = useState<{ photos: ExamplePhoto[]; i: number; theme: string } | null>(null);
  const [, tick] = useState(0);

  const load = useCallback(async () => {
    try {
      const out: Board = await api(`${WS}/reports/${reportId}/board${team ? `?team=${team}` : ""}`);
      setB(out); setErr(null);
      if (!team) setTeam(out.team);
    } catch (e) { setErr(e instanceof Error ? e.message : "Could not load"); }
  }, [reportId, team]);
  useEffect(() => { load(); }, [load]);
  const inFlight = b?.runs.find((r) => r.status === "queued" || r.status === "running") ?? null;
  useEffect(() => {
    if (!inFlight) return;
    const t1 = setInterval(load, 4000);
    const t2 = setInterval(() => tick((x) => x + 1), 1000);
    return () => { clearInterval(t1); clearInterval(t2); };
  }, [inFlight?.id, load]); // eslint-disable-line react-hooks/exhaustive-deps

  const finished = (b?.runs ?? []).filter((r) => r.status === "done" || (r.recs.length > 0 && r.status !== "running"));
  const newest = finished.length ? finished[finished.length - 1] : null;
  const lastNewest = useRef<number | null>(null);
  useEffect(() => {
    if ((newest?.id ?? null) !== lastNewest.current) { lastNewest.current = newest?.id ?? null; setView(newest?.id ?? null); }
  }, [newest?.id]);
  const active = finished.find((r) => r.id === view) ?? newest;
  const roundNo = new Map(finished.map((r, i) => [r.id, i + 1]));

  async function start() {
    if (!b) return;
    setStarting(true); setErr(null);
    try { await api(`${WS}/reports/${reportId}/runs`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ team: b.team }) }); await load(); }
    catch (e) { setErr(e instanceof Error ? e.message : "Could not start"); }
    finally { setStarting(false); }
  }
  async function cancel(id: number) {
    if (!confirm("Cancel this search? Anything already spent on it stays in Costs.")) return;
    await api(`${WS}/ws-runs/${id}/cancel`, { method: "POST" }).catch(() => null);
    load();
  }
  async function del(r: WsRunOut) {
    if (!confirm(`Delete Round ${roundNo.get(r.id)} and its products? Your Good / Bad marks are kept.`)) return;
    await api(`${WS}/ws-runs/${r.id}`, { method: "DELETE" }).catch((e) => setErr(e instanceof Error ? e.message : "Could not delete"));
    load();
  }
  async function mark(rec: WsRec, verdict: "good" | "bad", note: string | null) {
    try {
      await api(`${WS}/ws-recs/${rec.id}/feedback`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ verdict, note }) });
      load();
    } catch (e) { setErr(e instanceof Error ? e.message : "Could not save"); }
  }

  if (!b) return <p className="text-sm text-stone-500">{err ?? "Loading…"}</p>;
  const picks = active ? active.recs.filter((x) => x.kind === "pick") : [];
  const rated = picks.filter((x) => x.feedback).length;
  const elapsed = inFlight?.started_at ? Math.max(0, Math.round((Date.now() - new Date(/[zZ]|[+-]\d\d:\d\d$/.test(inFlight.started_at) ? inFlight.started_at : inFlight.started_at + "Z").getTime()) / 1000)) : 0;
  const themesTotal = inFlight?.progress?.themes?.length ?? b.themes.length;
  const themesDone = inFlight?.progress?.themes?.filter((t) => ["done", "failed", "cancelled"].includes(t.state)).length ?? 0;

  return (
    <div className="space-y-4">
      <div className="bg-white border border-stone-200 rounded-2xl p-4 space-y-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div role="tablist" aria-label="Teams" className="flex flex-wrap gap-1 border border-stone-200 rounded-xl p-1">
            {b.teams.map((t) => (
              <button key={t.key} type="button" role="tab" aria-selected={t.key === b.team} onClick={() => { setTeam(t.key); setB(null); }}
                      className={clsx("px-3.5 py-2 rounded-lg text-sm", t.key === b.team ? "bg-stone-900 text-white font-semibold" : "text-stone-600 hover:bg-stone-100 font-medium")}>
                {t.label} <span className={clsx("text-xs", t.key === b.team ? "text-stone-300" : "text-stone-500")}>· {t.families.join(", ")}</span>
              </button>
            ))}
          </div>
          <div className="flex flex-col items-stretch gap-1.5">
            <button type="button" onClick={start} disabled={starting || !!inFlight}
                    className="h-12 px-6 rounded-xl bg-stone-900 text-white text-base font-bold hover:bg-stone-700 disabled:opacity-60">
              {inFlight ? "Finding products…" : starting ? "Starting…" : finished.length ? "Find More Products" : "Find Products"}
            </button>
            {active && picks.length > 0 && (
              <div className="flex items-center gap-2 text-[11px] text-stone-600">
                <div className="flex-1 h-1.5 rounded-full bg-stone-200 overflow-hidden" aria-hidden="true">
                  <div className="h-full rounded-full bg-emerald-600" style={{ width: `${Math.round((100 * rated) / picks.length)}%` }} />
                </div>
                <span className="whitespace-nowrap">Round {roundNo.get(active.id)}: {rated} of {picks.length} rated</span>
              </div>
            )}
          </div>
        </div>
        <p className="text-xs text-stone-500">
          {b.themes.length} approved theme{b.themes.length === 1 ? "" : "s"}, up to 5 products each. Price band and AI prompt are {b.teams.find((t) => t.key === b.team)?.label}&apos;s settings from Aldi Trends.
        </p>
        {finished.length > 0 && (
          <div role="tablist" aria-label="Rounds" className="flex flex-wrap gap-2">
            {finished.map((r) => {
              const on = r.id === active?.id;
              const n = r.recs.filter((x) => x.kind === "pick").length;
              const todo = r.recs.filter((x) => x.kind === "pick" && !x.feedback).length;
              return (
                <div key={r.id} className={clsx("inline-flex items-stretch rounded-xl overflow-hidden border", on ? "bg-stone-900 border-stone-900 text-white" : "bg-white border-stone-300")}>
                  <button type="button" role="tab" aria-selected={on} onClick={() => setView(r.id)} className="flex flex-col items-start px-3.5 py-2 text-left">
                    <span className="text-sm font-semibold">Round {roundNo.get(r.id)}{r.id === newest?.id && finished.length > 1 && <span className="ml-1.5 px-1.5 rounded-full bg-amber-100 text-amber-800 text-[10px] font-bold">New</span>}</span>
                    <span className={clsx("text-xs", on ? "text-stone-300" : todo ? "text-blue-700 font-semibold" : "text-stone-500")}>{n} products · {todo ? `${todo} to review` : "all rated"} · ${r.cost_usd.toFixed(2)}</span>
                  </button>
                  <button type="button" onClick={() => del(r)} aria-label={`Delete Round ${roundNo.get(r.id)}`} title={`Delete Round ${roundNo.get(r.id)}`}
                          className={clsx("w-9 text-lg border-l", on ? "border-stone-700 text-stone-200 hover:bg-stone-800" : "border-stone-200 text-stone-500 hover:bg-red-50 hover:text-red-700")}>×</button>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {err && <div className="bg-rose-50 border border-rose-200 text-rose-800 text-sm rounded-xl px-4 py-3">{err}</div>}

      {inFlight && (
        <div className="rounded-2xl border border-amber-200 bg-amber-50 p-5 space-y-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h4 className="text-base font-bold text-stone-900">Finding white-space products · {themesDone} of {themesTotal} themes done</h4>
            <span className="text-xs text-stone-600 tabular-nums">{Math.floor(elapsed / 60)}:{String(elapsed % 60).padStart(2, "0")} so far · about 2 minutes per theme, 3 at a time</span>
          </div>
          <div className="h-2 rounded-full bg-amber-200 overflow-hidden"><div className="h-full rounded-full bg-amber-600 transition-all" style={{ width: `${Math.max(4, Math.round((100 * themesDone) / Math.max(1, themesTotal)))}%` }} /></div>
          <ul className="grid grid-cols-1 md:grid-cols-2 gap-2">
            {(inFlight.progress?.themes ?? []).map((t) => (
              <li key={t.trend_id} className="bg-white border border-amber-200 rounded-xl px-3 py-2 flex items-center justify-between gap-2 text-sm">
                <span className="font-semibold text-stone-900 truncate">{t.name}</span>
                <span className={clsx("text-xs whitespace-nowrap", t.state === "done" ? "text-emerald-800 font-semibold" : t.state === "failed" ? "text-rose-700" : "text-amber-900")}>
                  {STATE_LABEL[t.state] ?? t.state}
                  {t.state === "searching" && t.queries ? ` · ${t.queries_done ?? 0}/${t.queries}` : ""}
                  {t.state === "checking" && t.to_verify ? ` · ${t.checked ?? 0}/${t.to_verify}` : ""}
                  {t.state === "done" ? ` · ${t.picks ?? 0} found` : ""}
                </span>
              </li>
            ))}
          </ul>
          <div className="flex justify-end">
            <button type="button" onClick={() => cancel(inFlight.id)} className="h-9 px-3.5 rounded-lg border border-stone-300 bg-white text-sm font-medium hover:bg-stone-100">Cancel</button>
          </div>
        </div>
      )}

      {!active && !inFlight && (
        <div className="bg-white border border-stone-200 rounded-2xl p-6 text-sm text-stone-600">
          Find Products searches each approved theme for up to 5 products {b.teams.find((t) => t.key === b.team)?.label} could develop for ALDI: mostly new versions of ALDI&apos;s own {b.label} products.
        </div>
      )}

      {active && b.themes.map((t) => {
        const tp = active.recs.filter((x) => x.trend_id === t.trend_id && x.kind === "pick");
        const tm = active.recs.filter((x) => x.trend_id === t.trend_id && x.kind === "near_miss");
        const status = active.progress?.themes?.find((x) => x.trend_id === t.trend_id);
        return (
          <section key={t.trend_id} aria-label={t.theme} className="bg-white border border-stone-200 rounded-2xl p-5 space-y-3">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1">
                <div className="flex items-center gap-2">
                  <h4 className="text-lg font-extrabold text-stone-900">{t.theme}</h4>
                  <span className={clsx("px-2.5 py-0.5 rounded-full text-xs font-bold", RESULT_STYLE[t.result])}>{t.result === "thin" ? "Thin season" : RESULT_LABEL[t.result]}</span>
                </div>
                {t.reason && <p className="text-sm text-stone-600 italic">{t.reason}</p>}
                <SeenAt retailers={t.retailers} count={t.retailer_count} total={b.retailer_total} />
                <p className="text-xs text-stone-500">In ALDI&apos;s range: {t.aldi_match}</p>
              </div>
              {t.examples.length > 0 && (() => {
                const photos: ExamplePhoto[] = t.example_photos?.length
                  ? t.example_photos
                  : t.examples.map((u) => ({ crop: u, full: u, retailer: null }));
                return (
                  <div className="flex gap-1.5" aria-label="In-store examples">
                    {photos.map((ph, i) => (
                      <button key={ph.crop} type="button" onClick={() => setViewer({ photos, i, theme: t.theme })}
                              aria-label={`Enlarge in-store photo ${i + 1}${ph.retailer ? ` from ${ph.retailer}` : ""}`}
                              title={`Seen in store${ph.retailer ? ` at ${ph.retailer}` : ""} · click to enlarge`}
                              className="rounded-lg overflow-hidden ring-offset-1 hover:ring-2 hover:ring-stone-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-600">
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img src={`${API_BASE}${ph.crop}`} alt="" className="w-12 h-12 object-cover bg-stone-100" />
                      </button>
                    ))}
                  </div>
                );
              })()}
            </div>
            {t.search_ideas.length > 0 && (
              <div className="flex flex-wrap gap-1.5">{t.search_ideas.map((s) => <span key={s} className="px-2.5 py-0.5 rounded-full bg-stone-900 text-white text-xs font-semibold">{s}</span>)}</div>
            )}
            {tp.length === 0 ? (
              <p className="text-sm text-stone-500">{status?.state === "failed" ? `The search for this theme failed: ${status.error ?? ""}` : "No product met every criterion for this theme this round."}</p>
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
                {tp.map((x) => <WsCard key={x.id} x={x} onMark={mark} />)}
              </div>
            )}
            {tm.length > 0 && (
              <div className="space-y-2">
                <button type="button" onClick={() => setClosedMisses((o) => ({ ...o, [t.trend_id]: !o[t.trend_id] }))} className="text-xs font-semibold text-stone-600 hover:text-stone-900">
                  {!closedMisses[t.trend_id] ? "▾" : "▸"} {tm.length} near miss{tm.length === 1 ? "" : "es"} · close calls; a Good tells the next round you&apos;d take it anyway
                </button>
                {!closedMisses[t.trend_id] && (
                  <ul className="space-y-1.5">
                    {tm.map((x) => (
                      <li key={x.id} className="flex flex-wrap items-center gap-2 border border-stone-200 rounded-lg px-3 py-2 text-sm">
                        <a href={x.url} target="_blank" rel="noopener noreferrer" className="font-semibold text-blue-700 hover:underline">{x.product_name}</a>
                        <span className="text-stone-600">{x.retailer}{x.price_usd != null ? ` · $${x.price_usd.toFixed(0)}` : ""}</span>
                        {x.fails && <span className="text-xs text-stone-500">missed: {x.fails}</span>}
                        <span className="ml-auto flex gap-1.5"><Verdict x={x} onMark={mark} /></span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </section>
        );
      })}
      {viewer && <PhotoViewer {...viewer} onClose={() => setViewer(null)} onMove={(i) => setViewer({ ...viewer, i })} />}
    </div>
  );
}

// Full shelf photo for an in-store example, with the crop that was matched,
// its retailer, and arrows / keys to step through the theme's photos.
function PhotoViewer({ photos, i, theme, onClose, onMove }: {
  photos: ExamplePhoto[]; i: number; theme: string; onClose: () => void; onMove: (i: number) => void;
}) {
  const ph = photos[i];
  const [full, setFull] = useState(true);
  useEffect(() => { setFull(true); }, [i]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "ArrowRight" && i < photos.length - 1) onMove(i + 1);
      if (e.key === "ArrowLeft" && i > 0) onMove(i - 1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [i, photos.length, onClose, onMove]);
  return (
    <div role="dialog" aria-modal="true" aria-label={`In-store photo for ${theme}`}
         className="fixed inset-0 z-50 bg-black/80 flex items-center justify-center p-4" onClick={onClose}>
      <div className="relative bg-white rounded-2xl max-w-5xl w-full max-h-[92vh] flex flex-col overflow-hidden" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between gap-3 px-4 py-2.5 border-b border-stone-200">
          <div className="text-sm">
            <span className="font-bold text-stone-900">{theme}</span>
            {ph.retailer && <span className={clsx("ml-2 px-2 py-0.5 rounded-full text-[11px] font-semibold", retailerColour(ph.retailer))}>{ph.retailer}</span>}
            <span className="ml-2 text-xs text-stone-500">{i + 1} of {photos.length}</span>
          </div>
          <div className="flex items-center gap-2">
            {ph.full !== ph.crop && (
              <div className="flex rounded-lg border border-stone-200 p-0.5 text-xs" role="group" aria-label="View">
                <button type="button" onClick={() => setFull(true)} aria-pressed={full}
                        className={clsx("px-2.5 py-1 rounded-md", full ? "bg-stone-900 text-white font-semibold" : "text-stone-600")}>Full photo</button>
                <button type="button" onClick={() => setFull(false)} aria-pressed={!full}
                        className={clsx("px-2.5 py-1 rounded-md", !full ? "bg-stone-900 text-white font-semibold" : "text-stone-600")}>Product</button>
              </div>
            )}
            <a href={`${API_BASE}${full ? ph.full : ph.crop}`} target="_blank" rel="noopener noreferrer" className="text-xs font-semibold text-blue-700 hover:underline">Open in new tab</a>
            <button type="button" onClick={onClose} aria-label="Close" className="w-8 h-8 rounded-lg text-xl text-stone-600 hover:bg-stone-100">×</button>
          </div>
        </div>
        <div className="relative flex-1 min-h-[50vh] bg-stone-900 flex items-center justify-center">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img key={`${i}-${full}`} src={`${API_BASE}${full ? ph.full : ph.crop}`} alt={`In-store photo${ph.retailer ? ` at ${ph.retailer}` : ""}`}
               className="max-w-full max-h-[80vh] object-contain" />
          {i > 0 && (
            <button type="button" onClick={() => onMove(i - 1)} aria-label="Previous photo"
                    className="absolute left-2 top-1/2 -translate-y-1/2 w-10 h-10 rounded-full bg-white/90 text-xl font-bold hover:bg-white">‹</button>
          )}
          {i < photos.length - 1 && (
            <button type="button" onClick={() => onMove(i + 1)} aria-label="Next photo"
                    className="absolute right-2 top-1/2 -translate-y-1/2 w-10 h-10 rounded-full bg-white/90 text-xl font-bold hover:bg-white">›</button>
          )}
        </div>
      </div>
    </div>
  );
}

function Verdict({ x, onMark }: { x: WsRec; onMark: (x: WsRec, v: "good" | "bad", note: string | null) => void }) {
  const v = x.feedback?.verdict;
  return (
    <>
      <button type="button" aria-pressed={v === "good"} onClick={() => v !== "good" && onMark(x, "good", x.feedback?.note ?? null)}
              className={clsx("h-8 px-3 rounded-lg text-xs font-medium border", v === "good" ? "bg-emerald-600 border-emerald-600 text-white" : "bg-white border-stone-300 hover:bg-emerald-50")}>👍 Good</button>
      <button type="button" aria-pressed={v === "bad"} onClick={() => v !== "bad" && onMark(x, "bad", x.feedback?.note ?? null)}
              className={clsx("h-8 px-3 rounded-lg text-xs font-medium border", v === "bad" ? "bg-rose-600 border-rose-600 text-white" : "bg-white border-stone-300 hover:bg-rose-50")}>👎 Bad</button>
    </>
  );
}

function WsCard({ x, onMark }: { x: WsRec; onMark: (x: WsRec, v: "good" | "bad", note: string | null) => void }) {
  const [note, setNote] = useState(x.feedback?.note ?? "");
  useEffect(() => { setNote(x.feedback?.note ?? ""); }, [x.feedback?.note]);
  const src = imgSrc(x.thumbnail_url);
  const v = x.feedback?.verdict;
  return (
    <article className={clsx("rounded-xl border p-2.5 flex flex-col gap-1.5", v === "good" ? "border-emerald-300" : v === "bad" ? "border-rose-300 opacity-75" : "border-stone-200")}>
      <div className="relative h-32 rounded-lg bg-stone-100 overflow-hidden">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        {src && <img src={src} alt={x.product_name} className="w-full h-full object-cover" />}
        {x.new_type && <span className="absolute top-1.5 right-1.5 px-2 py-0.5 rounded-full bg-violet-700 text-white text-[10px] font-bold">New product type</span>}
        {!x.feedback && <span className="absolute top-1.5 left-1.5 px-1.5 py-0.5 rounded-full bg-blue-50 text-blue-700 text-[10px] font-semibold">To review</span>}
      </div>
      <a href={x.url} target="_blank" rel="noopener noreferrer" className="text-sm font-semibold text-blue-700 hover:underline leading-snug">{x.product_name}</a>
      <span className="text-xs"><strong>{x.retailer ?? new URL(x.url).hostname}</strong>{x.price_usd != null ? ` · $${x.price_usd.toFixed(2)}` : ""}</span>
      {x.new_type ? (
        <span className="text-[11px] bg-violet-50 text-violet-900 rounded-lg px-2 py-1.5 leading-snug">Not a version of an ALDI product: a new type for this category{x.change_note ? ` · ${x.change_note}` : ""}</span>
      ) : (
        <span className="text-[11px] bg-stone-100 rounded-lg px-2 py-1.5 leading-snug">
          <span className="text-stone-500">Variation of</span> {x.variation_of}<br />
          <span className="text-stone-500">Changed:</span> <strong>{x.change_note || x.changed}</strong>
        </span>
      )}
      {x.how_it_matches && <span className="text-[11px] text-stone-600 leading-snug">{x.how_it_matches}</span>}
      <div className="flex flex-wrap gap-1.5 pt-0.5"><Verdict x={x} onMark={onMark} /></div>
      {x.feedback && (
        <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Why? (optional, press Enter)" aria-label="Reason"
               onKeyDown={(e) => { if (e.key === "Enter" && v) onMark(x, v as "good" | "bad", note); }}
               onBlur={() => { if (v && note !== (x.feedback?.note ?? "")) onMark(x, v as "good" | "bad", note); }}
               className="text-xs border border-stone-300 rounded-md px-2 py-1" />
      )}
    </article>
  );
}
