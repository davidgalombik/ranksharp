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
}
interface Counts { covered: number; thin: number; gap: number; no_fit: number; on: number }
interface ReportSummary {
  id: number; month: string; category: string; label: string;
  range_status: "empty" | "extracting" | "ready" | "failed"; range_error: string | null; item_count: number;
  range_checked_at: string | null; coverage_status: "none" | "queued" | "running" | "ready" | "failed";
  coverage_error: string | null; coverage_counts: Counts; gaps_approved_at: string | null;
}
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
}
interface ReportDetail extends ReportSummary {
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
  const [data, setData] = useState<{ analysis: Analysis | null; reports: ReportSummary[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [changing, setChanging] = useState(false);
  const [analyses, setAnalyses] = useState<Analysis[] | null>(null);

  const load = useCallback(async () => {
    try { setData(await api(`${WS}/months/${month}`)); setError(null); }
    catch (e) { setError(e instanceof Error ? e.message : "Could not load"); }
  }, [month]);
  useEffect(() => { setData(null); load(); }, [load]);
  const busy = !!data?.reports.some((r) => r.range_status === "extracting" || ["queued", "running"].includes(r.coverage_status));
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
    const [rid, gen] = v === "default" ? [null, null] : v.split(":").map(Number);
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
            {months.map((m) => <option key={m} value={m}>{monthLabel(m)} → white space for {monthLabel(shiftMonth(m, 11))}</option>)}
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
                <option value="default">Default: US · All retailers · this month · latest Set</option>
                {(analyses ?? []).map((a) => <option key={`${a.report_id}:${a.generation}`} value={`${a.report_id}:${a.generation}`}>{a.label}</option>)}
              </select>
            ) : (
              <button type="button" onClick={openChange} className="text-xs font-semibold text-blue-700 hover:underline">Change analysis</button>
            )}
          </div>
          <div className="border border-dashed border-stone-200 rounded-xl p-3.5 space-y-1 text-stone-500">
            <div className="text-sm font-bold">Trend Bible</div>
            <p className="text-xs">Upload arrives with step 3 (finding white-space products).</p>
          </div>
          <div className="border border-dashed border-stone-200 rounded-xl p-3.5 space-y-1 text-stone-500">
            <div className="text-sm font-bold">Market &amp; season</div>
            <p className="text-xs">US. Season settings arrive with step 3.</p>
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
    { label: "White space", detail: gapsDone ? "Coming next" : "Runs after gaps are approved", state: "todo" },
  ];
  const badge = gapsDone ? ["Gaps approved", "bg-emerald-100 text-emerald-900"]
    : rangeDone || r.item_count ? ["Needs you", "bg-amber-100 text-amber-900"] : ["Not started", "bg-stone-100 text-stone-700"];
  const cta = gapsDone ? ["Open report", 2] : rangeDone ? ["Review gaps", 2] : r.item_count || r.range_status === "extracting" ? ["Check the range", 1] : ["Upload ALDI range", 1];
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
        <span className="text-sm text-stone-500">White space for {monthLabel(shiftMonth(d.month, 11))}</span>
      </div>

      <ol className="grid grid-cols-1 sm:grid-cols-3 gap-2" aria-label="Steps">
        {stepLabels.map((label, i) => {
          const n = i + 1;
          const s = stepState(n);
          const disabled = n === 2 ? !rangeDone && d.coverage_status === "none" : n === 3;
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
                {label}{n === 1 && d.item_count ? ` · ${d.item_count} products` : ""}{n === 3 ? " (coming next)" : ""}
              </button>
            </li>
          );
        })}
      </ol>

      {error && <div className="bg-rose-50 border border-rose-200 text-rose-800 text-sm rounded-xl px-4 py-3">{error}</div>}
      {current === 1 && <RangeStep d={d} setD={setD} reload={load} onNext={() => onNavigate({ report: d.id, step: 2 })} />}
      {current === 2 && <GapsStep d={d} setD={setD} onBackToRange={() => onNavigate({ report: d.id, step: 1 })} />}
      {current === 3 && (
        <div className="bg-white border border-stone-200 rounded-2xl p-6 text-sm text-stone-600">
          Step 3, finding white-space products for the approved themes, is being built next.
        </div>
      )}
    </div>
  );
}

// ── Step 1: ALDI range ────────────────────────────────────────────────────────

function Thumb({ upload, bbox }: { upload?: Upload; bbox?: number[] | null }) {
  if (!upload) return <span className="block w-11 h-11 rounded-md bg-stone-100" />;
  const src = `${API_BASE}${upload.image_url}`;
  if (!bbox) return <span className="block w-11 h-11 rounded-md bg-stone-100 bg-cover bg-center" style={{ backgroundImage: `url(${src})` }} />;
  const [x, y, w, h] = bbox;
  return (
    <span className="block w-11 h-11 rounded-md bg-stone-100 bg-no-repeat" title="Cropped from the upload"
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
    (d.analysis.report_id !== d.coverage_analysis.report_id || d.analysis.generation !== d.coverage_analysis.generation);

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
          Approved {new Date(d.gaps_approved_at + "Z").toLocaleString()}. Step 3, finding white-space products for these themes, is being built next. Editing the list clears the approval.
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
                  {r.reason && <div className="text-xs text-stone-500 mt-1 italic">{r.reason}</div>}
                </td>
                <td className={clsx("px-3 py-3 text-stone-700", !r.on && "opacity-70")}>{r.aldi_match}</td>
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
        <span className="text-sm text-stone-600">Approving marks <strong className="text-stone-900">{on.length} theme{on.length === 1 ? "" : "s"}</strong> for the white-space search (step 3, coming next).</span>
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
