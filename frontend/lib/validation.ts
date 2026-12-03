/**
 * Simulation & Validation data (requirements 8, 9, 10.3, 11.5, 11.6; design 8 and 10.4).
 *
 * All view state lives in the URL: the variant whose M is overlaid and whose totals are shown, the metric (total or per
 * scheduled departure), the flights treatment (all flights, or position-unknown removed), and the airport for the state
 * strip and the two mechanism panels.
 */
import { apiBaseUrl, apiGet, type ApiResult, type Fetcher } from "@/lib/api";
import { INCIDENT_ID } from "@/lib/overview";
import type { Incident, LabelledValue, Source, ValidationList, ValidationSummary } from "@/lib/types";

// --- API shapes ---------------------------------------------------------------------------------------------------

export const RAW = "total_excess_departure_delay_minutes";
export const NORM = "excess_departure_delay_minutes_per_scheduled_departure";
export type MetricGroup = typeof RAW | typeof NORM;

export type Fields = "observed" | "control_mean" | "control_min" | "control_max" | "D" | "M" | "E" | "R" | "percentage_error";
export type Group = Record<Fields, LabelledValue> & { control_values?: Record<string, LabelledValue> };

export interface Counts {
  incident: Record<string, LabelledValue>;
  controls?: Record<string, Record<string, LabelledValue>>;
  removed_by_position_variant?: { incident: LabelledValue; controls: Record<string, LabelledValue> };
}

export interface Metrics {
  counts: Counts;
  total_excess_departure_delay_minutes: Group;
  excess_departure_delay_minutes_per_scheduled_departure: Group;
}

export interface HourRow extends Metrics {
  hour_utc: string;
  in_window: boolean;
}

export type HourKey = "D_raw" | "D_per_departure" | "M_raw" | "M_per_departure";

export interface PositionBlock {
  network_window_totals: Metrics;
  peak_hour_utc: Record<HourKey, string>;
  recovery_hour_utc: Record<HourKey, string>;
  hourly_network: HourRow[];
  reporting_airports: { rule: string | null; airports: string[] | null; window_total: Metrics };
}

export interface Decision {
  day: string;
  decision: "retained" | "flagged" | "excluded" | string;
  reason: string;
  source_id: string | null;
}

export interface Detail {
  record_id: string;
  variant: string;
  description: string | null;
  detail: string;
  results_sha256: string;
  config_sha256: string | null;
  links: { outage_run_id: string; no_outage_run_id: string };
  t0_utc: string;
  summary_window_utc: { start: string; end: string };
  thresholds: Record<string, LabelledValue>;
  not_recovered_text: string;
  control_days: { used: string[]; decisions: Decision[] };
  position_unknown_flights: LabelledValue | null;
  positions: Record<Treatment, PositionBlock>;
  limitations: { kind: string; text: string }[];
}

export interface CauseCell {
  incident: LabelledValue;
  control_mean: LabelledValue;
  control_min?: LabelledValue;
  control_max?: LabelledValue;
  difference: LabelledValue;
}

export interface Panels {
  record_id: string;
  variant: string;
  airport: string;
  title: string;
  note: string;
  summary_window_utc: { start: string; end: string };
  observed: {
    label: string;
    title: string;
    notes: string[];
    not_attributed: string[];
    unit: string;
    airport_side: string;
    rows: { airport: string; hour_utc: string; causes: Record<string, CauseCell> }[];
    network_window_totals: Record<string, Record<"incident" | "control_mean" | "difference", LabelledValue>>;
  };
  modelled: {
    label: string;
    title: string;
    note: string;
    unit: string;
    airport_side: string;
    rows: { airport: string; hour_utc: string; baseline: Record<string, LabelledValue>; outage: Record<string, LabelledValue>; m: Record<string, LabelledValue> }[];
    network_window_totals: Record<string, Record<"baseline" | "outage" | "m", LabelledValue>>;
  };
}

export interface StateSample {
  time_utc: string;
  state: string;
  queue_length: LabelledValue;
}

export interface States {
  run_id: string;
  t0_utc: string;
  airports: { airport: string; label: string; samples: StateSample[]; recovery_times_utc: (string | null)[] }[];
}

export interface Scenario {
  id: string;
  name: string;
  parent_id: string | null;
  source: string;
  variant: string | null;
  run_ids: string[];
}

export interface RunRecord {
  id: string;
  scenario: { id: string; name: string | null };
  source: string;
  variant: string | null;
  role: string | null;
  engine_version: string;
  config_sha256: string | null;
  dataset_files: LabelledValue;
  dataset_sha256s: Record<string, string>;
  git_commit: string | null;
  seed: number | null;
  started_at: string;
  results: { path: string; sha256: string | null; present: boolean };
  artifacts_note?: string;
}

export interface VerifyResult {
  run_id: string;
  source: string;
  engine_version: string;
  byte_identical: boolean;
  stored_result_sha256: string;
  rerun_result_sha256: string | null;
  recorded_result_sha256: string | null;
  matches_frozen_record: boolean | null;
  problem: string | null;
}

export interface LimitationsDoc {
  path: string;
  sha256: string;
  markdown: string;
}

// --- URL state ------------------------------------------------------------------------------------------------------

export type Treatment = "included" | "excluded";
export type Metric = "total" | "per_departure";

export interface ValidationParams {
  variant: string;
  metric: Metric;
  flights: Treatment;
  airport: string;
}

export const DEFAULTS: ValidationParams = { variant: "baseline", metric: "total", flights: "included", airport: "ATL" };

type SearchParams = Record<string, string | string[] | undefined>;
const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);

export function parseParams(sp: SearchParams): ValidationParams {
  const variant = one(sp.variant) ?? "";
  const airport = (one(sp.airport) ?? "").toUpperCase();
  return {
    variant: /^[a-z0-9_]{1,40}$/i.test(variant) ? variant : DEFAULTS.variant,
    metric: one(sp.metric) === "per_departure" ? "per_departure" : "total",
    flights: one(sp.flights) === "excluded" ? "excluded" : "included",
    airport: /^[A-Z0-9]{3}$/.test(airport) ? airport : DEFAULTS.airport,
  };
}

export function hrefWith(params: ValidationParams, change: Partial<ValidationParams> = {}, anchor = ""): string {
  const p = { ...params, ...change };
  const q = new URLSearchParams();
  for (const k of ["variant", "metric", "flights", "airport"] as const) if (p[k] !== DEFAULTS[k]) q.set(k, p[k]);
  const s = q.toString();
  return `/validation${s ? `?${s}` : ""}${anchor}`;
}

export function groupOf(metric: Metric): MetricGroup {
  return metric === "total" ? RAW : NORM;
}

// --- loading ----------------------------------------------------------------------------------------------------------

export interface ValidationPageData {
  list: ApiResult<ValidationList>;
  incident: ApiResult<Incident>;
  sources: ApiResult<Source[]>;
  baseline: ApiResult<Detail> | null;
  selected: ApiResult<Detail> | null; // the selected variant; the same object as baseline when that is selected
  panels: ApiResult<Panels> | null;
  states: { outage: ApiResult<States>; noOutage: ApiResult<States> } | null;
  runs: ApiResult<RunRecord>[];
  scenarios: ApiResult<Scenario[]>;
  limitations: ApiResult<LimitationsDoc>;
  /** Snapshot mode only: the re-run-and-verify answer stored for each frozen run when the snapshot was exported. */
  stored: Record<string, ApiResult<VerifyResult>> | null;
}

export interface LoadOptions {
  /** Read each frozen run's stored verify answer (GET /runs/{id}/verify from the snapshot) instead of offering a re-run. */
  storedVerification?: boolean;
}

export async function loadValidationPage(
  params: ValidationParams,
  fetcher: Fetcher = fetch,
  base: string = apiBaseUrl(),
  incidentId: string = INCIDENT_ID,
  options: LoadOptions = {},
): Promise<ValidationPageData> {
  const id = encodeURIComponent(incidentId);
  const get = <T,>(path: string) => apiGet<T>(path, fetcher, base);
  const [list, incident, sources, scenarios, limitations] = await Promise.all([
    get<ValidationList>("/validation"),
    get<Incident>(`/incidents/${id}`),
    get<Source[]>(`/incidents/${id}/sources`),
    get<Scenario[]>("/scenarios"),
    get<LimitationsDoc>("/docs/limitations"),
  ]);
  let baseline: ApiResult<Detail> | null = null;
  let selected: ApiResult<Detail> | null = null;
  let panels: ApiResult<Panels> | null = null;
  let states: ValidationPageData["states"] = null;
  if (list.kind === "ok") {
    const records = list.data.records;
    const b = records.find((r) => r.variant === "baseline");
    const s = records.find((r) => r.variant === params.variant) ?? b;
    const air = encodeURIComponent(params.airport);
    const [bd, sd, pn, so, sn] = await Promise.all([
      b ? get<Detail>(`/validation/${encodeURIComponent(b.record_id)}?panels=false`) : Promise.resolve(null),
      s && s !== b ? get<Detail>(`/validation/${encodeURIComponent(s.record_id)}?panels=false`) : Promise.resolve(null),
      s ? get<Panels>(`/validation/${encodeURIComponent(s.record_id)}/panels?airport=${air}`) : Promise.resolve(null),
      s ? get<States>(`/runs/${encodeURIComponent(s.outage_run_id)}/states?airport=${air}`) : Promise.resolve(null),
      s ? get<States>(`/runs/${encodeURIComponent(s.no_outage_run_id)}/states?airport=${air}`) : Promise.resolve(null),
    ]);
    baseline = bd;
    selected = sd ?? bd;
    panels = pn;
    states = so && sn ? { outage: so, noOutage: sn } : null;
  }
  const runIds = scenarios.kind === "ok" ? [...new Set(scenarios.data.flatMap((s) => s.run_ids))] : [];
  const runs = await Promise.all(runIds.map((rid) => get<RunRecord>(`/runs/${encodeURIComponent(rid)}`)));
  let stored: ValidationPageData["stored"] = null;
  if (options.storedVerification) {
    const frozen = runs.flatMap((r) => (r.kind === "ok" && r.data.source === "frozen" && r.data.results.present ? [r.data.id] : []));
    const answers = await Promise.all(frozen.map((rid) => get<VerifyResult>(`/runs/${encodeURIComponent(rid)}/verify`)));
    stored = Object.fromEntries(frozen.map((rid, i) => [rid, answers[i]!]));
  }
  return { list, incident, sources, baseline, selected, panels, states, runs, scenarios, limitations, stored };
}

// --- the hourly series ---------------------------------------------------------------------------------------------

export interface SeriesPoint {
  hour: string;
  inWindow: boolean;
  D: LabelledValue;
  M: LabelledValue;
  overlayM: LabelledValue | null;
  observed: LabelledValue;
  controlMean: LabelledValue;
  controlMin: LabelledValue;
  controlMax: LabelledValue;
  /** The control days' spread around their mean, in excess terms: control min − mean to control max − mean. */
  bandLo: LabelledValue;
  bandHi: LabelledValue;
}

function minus(a: LabelledValue, b: LabelledValue, label: string): LabelledValue {
  return { value: a.value === null || b.value === null ? null : a.value - b.value, label, unit: a.unit };
}

export function seriesOf(baseline: Detail, overlay: Detail | null, params: ValidationParams): SeriesPoint[] {
  const group = groupOf(params.metric);
  const over = new Map((overlay?.positions[params.flights].hourly_network ?? []).map((h) => [h.hour_utc, h[group].M]));
  return baseline.positions[params.flights].hourly_network.map((h) => {
    const g = h[group];
    return {
      hour: h.hour_utc,
      inWindow: h.in_window,
      D: g.D,
      M: g.M,
      overlayM: overlay ? (over.get(h.hour_utc) ?? { ...g.M, value: null }) : null,
      observed: g.observed,
      controlMean: g.control_mean,
      controlMin: g.control_min,
      controlMax: g.control_max,
      bandLo: minus(g.control_min, g.control_mean, g.control_min.label),
      bandHi: minus(g.control_max, g.control_mean, g.control_max.label),
    };
  });
}

// --- the chart's continuous UTC time axis -------------------------------------------------------------------------

const HOUR_MS = 3_600_000;

/** The hero chart's geometry in viewBox units. Tick labels are 14 units on a 1000-unit canvas at least 800px wide. */
export const CHART = { W: 1000, H: 400, left: 84, right: 18, top: 16, bottom: 46, font: 14 } as const;

export interface TimeScale {
  t0: number;
  t1: number;
  /** The pixel x of a UTC instant (ISO string or epoch milliseconds). */
  x: (t: string | number) => number;
  /** The pixel x where an hourly value is drawn: the middle of its hour. */
  hourX: (hour: string) => number;
}

const ms = (t: string | number) => (typeof t === "number" ? t : new Date(t).getTime());

/**
 * A linear UTC scale from the first hour (or the window start, if earlier) to the end of the last hour (or the window
 * or lane end, if later). Hours without a row keep their real width.
 */
export function timeScale(points: SeriesPoint[], window: { start: string; end: string }, lanes: Lane[] = []): TimeScale {
  const starts = [...points.map((p) => ms(p.hour)), ms(window.start), ...lanes.map((l) => ms(l.start))];
  const ends = [...points.map((p) => ms(p.hour) + HOUR_MS), ms(window.end), ...lanes.map((l) => ms(l.end))];
  const t0 = Math.floor(Math.min(...starts) / HOUR_MS) * HOUR_MS;
  const t1 = Math.ceil(Math.max(...ends) / HOUR_MS) * HOUR_MS;
  const width = CHART.W - CHART.left - CHART.right;
  const x = (t: string | number) => CHART.left + ((ms(t) - t0) / Math.max(1, t1 - t0)) * width;
  return { t0, t1, x, hourX: (hour) => x(ms(hour) + HOUR_MS / 2) };
}

/** Every UTC hour divisible by three within the scale, as ISO strings. */
export function hourTicks(scale: TimeScale): string[] {
  const out: string[] = [];
  for (let t = Math.ceil(scale.t0 / (3 * HOUR_MS)) * 3 * HOUR_MS; t <= scale.t1; t += 3 * HOUR_MS) out.push(new Date(t).toISOString().replace(".000Z", "Z"));
  return out;
}

/** The points split wherever consecutive rows are more than one hour apart. */
export function contiguousRuns(points: SeriesPoint[]): SeriesPoint[][] {
  const runs: SeriesPoint[][] = [];
  points.forEach((p, i) => {
    if (i > 0 && ms(p.hour) - ms(points[i - 1]!.hour) === HOUR_MS) runs.at(-1)!.push(p);
    else runs.push([p]);
  });
  return runs;
}

/** The stretches of whole hours that have no row in the record, between the first and last row. */
export function hourGaps(points: SeriesPoint[]): { start: string; end: string; hours: number }[] {
  const iso = (t: number) => new Date(t).toISOString().replace(".000Z", "Z");
  const runs = contiguousRuns(points);
  return runs.slice(1).map((run, i) => {
    const start = ms(runs[i]!.at(-1)!.hour) + HOUR_MS;
    const end = ms(run[0]!.hour);
    return { start: iso(start), end: iso(end), hours: (end - start) / HOUR_MS };
  });
}

// --- ground-stop lanes ---------------------------------------------------------------------------------------------

export interface Lane {
  variant: string;
  text: string;
  start: string;
  end: string;
  selected: boolean;
}

/**
 * The selected ground stop (the baseline's window) as a solid lane, and each variant whose ground stop differs as a
 * dashed lane drawn only where it differs (so the staggered release shows the EWR/ATL window, not a copy of S1).
 */
const LANE_NAMES: Record<string, string> = {
  ground_stop_S2: "Ground stop S2 (FAA statements)",
  staggered_ewr_atl: "Staggered release",
};

export function groundStopLanes(records: ValidationSummary[]): Lane[] {
  const baseline = records.find((r) => r.variant === "baseline");
  if (!baseline?.ground_stop) return [];
  const key = (w: { start_utc: string; end_utc: string }) => `${w.start_utc}/${w.end_utc}`;
  const base = new Set(baseline.ground_stop.windows.map(key));
  const lanes: Lane[] = baseline.ground_stop.windows.map((w) => ({
    variant: "baseline", text: "Selected ground stop (S1)", start: w.start_utc, end: w.end_utc, selected: true,
  })); // fmt: skip
  for (const r of records) {
    if (r.variant === "baseline" || !r.ground_stop) continue;
    for (const w of r.ground_stop.windows) {
      if (base.has(key(w))) continue;
      const codes = (w as { airport_codes?: string[] | null }).airport_codes;
      const name = LANE_NAMES[r.variant] ?? r.variant;
      const text = codes ? `${name}: ${codes.join(" and ")} released early` : name;
      lanes.push({ variant: r.variant, text: `${text} (${r.variant})`, start: w.start_utc, end: w.end_utc, selected: false });
    }
  }
  return lanes;
}

// --- a small Markdown renderer for docs/limitations.md ----------------------------------------------------------

export type Block = { kind: "heading"; level: number; text: string } | { kind: "item"; text: string } | { kind: "paragraph"; text: string };

/** Headings (#, ##), list items ("- ", with indented continuation lines) and paragraphs. Enough for docs/limitations.md. */
export function parseMarkdown(markdown: string): Block[] {
  const blocks: Block[] = [];
  let current = null as Block | null;
  const flush = () => {
    if (current) blocks.push(current);
    current = null;
  };
  for (const raw of markdown.replace(/\r\n/g, "\n").split("\n")) {
    const line = raw.trimEnd();
    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    if (heading) {
      flush();
      blocks.push({ kind: "heading", level: heading[1]!.length, text: heading[2]! });
    } else if (/^- /.test(line)) {
      flush();
      current = { kind: "item", text: line.slice(2) };
    } else if (line.trim() === "") {
      flush();
    } else if (current) {
      current.text = `${current.text} ${line.trim()}`;
    } else {
      current = { kind: "paragraph", text: line.trim() };
    }
  }
  flush();
  return blocks;
}

export type Inline = { kind: "text" | "bold" | "code"; text: string };

export function parseInline(text: string): Inline[] {
  const out: Inline[] = [];
  const re = /(\*\*([^*]+)\*\*|`([^`]+)`)/g;
  let last = 0;
  for (let m = re.exec(text); m; m = re.exec(text)) {
    if (m.index > last) out.push({ kind: "text", text: text.slice(last, m.index) });
    out.push(m[2] !== undefined ? { kind: "bold", text: m[2] } : { kind: "code", text: m[3]! });
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push({ kind: "text", text: text.slice(last) });
  return out;
}
