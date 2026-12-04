/**
 * Dependency Network data (requirement 11.3 and 11.4, design 10.3).
 *
 * Airports are placed by latitude and longitude (airportsdata, or the documented override table, served by the API) on a
 * plain equirectangular canvas with no map tiles. Airports outside the contiguous US go into insets, and the dense
 * Northeast corridor gets an enlarged zoom inset. Labels are placed so they do not overlap, with leader lines when they
 * have to move away from their airport; a label that cannot be placed is left to the hover card and the tables.
 *
 * Node colour is D, M or R per scheduled departure over the summary window, from the baseline validation record's
 * per-airport totals (the committed bundle, so it works on a fresh clone). D and M share a sequential scale; R has its own
 * diverging scale centred on 0. Node size is scheduled departures. Edges are the aircraft-flow edges with at least the
 * threshold number of rotation links; width is the number of rotation links.
 *
 * All view state lives in the URL, so every selection is a link: it works from the keyboard and without client code.
 */
import { apiBaseUrl, apiGet, type ApiResult, type Fetcher } from "@/lib/api";
import { INCIDENT_ID } from "@/lib/overview";
import type { LabelledValue, ValidationList } from "@/lib/types";

// --- API shapes --------------------------------------------------------------------------------------------------

export interface Evidence {
  kind: string;
  description?: string;
  sha256?: string;
  days?: string[];
  note?: string;
  claim_id?: string;
}

export interface NetworkNode {
  id: string;
  iata: string;
  location: { lat: LabelledValue | null; lon: LabelledValue | null; source: string | null; note?: string };
  scheduled_departures: LabelledValue;
  scheduled_arrivals: LabelledValue;
  cancelled_departures: LabelledValue;
  diverted_departures: LabelledValue;
  position_unknown_departures: LabelledValue;
  departure_capacity_dependency: {
    type: string;
    classification: string;
    parameters: { departure_rate_per_hour: LabelledValue };
    evidence: Evidence[];
  };
}

export interface NetworkEdge {
  id: string;
  type: string;
  source: string;
  target: string;
  classification: string;
  parameters: { scheduled_flights: LabelledValue; rotation_links: LabelledValue };
  evidence: Evidence[];
}

export interface Network {
  incident_id: string;
  level: string;
  nodes: NetworkNode[];
  edges: NetworkEdge[];
  counts: Record<string, LabelledValue>;
}

export interface Simulated {
  sim_start_utc: string;
  sim_end_utc: string;
  fixed_at_observed: boolean;
  departure_delay: LabelledValue;
  components: Record<string, LabelledValue>;
  chain_status: string;
  availability_basis: string;
  chain_break_reasons: string[];
}

export interface Flight {
  flight_id: string;
  airline: string;
  flight_number: string;
  tail: string | null;
  origin: string;
  dest: string;
  sched_dep_utc: string;
  sched_arr_utc: string;
  actual_dep_utc: string | null;
  actual_arr_utc: string | null;
  observed_departure_delay: LabelledValue;
  fate: string;
  position_status: string | null;
  position_airport: string | null;
  availability_basis: string | null;
  position_unknown: boolean;
  break_reasons: string[];
  /** BTS delay-cause minutes by field name (CarrierDelay, WeatherDelay, NASDelay, SecurityDelay, LateAircraftDelay); a value is null when BTS left it empty. Absent in older recordings. */
  delay_causes?: Record<string, LabelledValue>;
  simulated?: { no_outage: Simulated | null; outage: Simulated | null };
}

export interface Dependency {
  id: string;
  type: string;
  source: string;
  target: string;
  parameters: Record<string, LabelledValue | string | boolean | null>;
  classification: string;
  evidence: Evidence[];
}

export interface AirportDetail {
  incident_id: string;
  airport: string;
  counts: { departures: LabelledValue; arrivals: LabelledValue; position_unknown_departures: LabelledValue };
  runs: { outage: string; no_outage: string } | null;
  simulated_note: string | null;
  departures: Flight[];
  arrivals: Flight[];
  dependencies: Dependency[];
  dataset_evidence: Evidence[];
}

export interface TailDetail {
  incident_id: string;
  tail: string;
  runs: { outage: string; no_outage: string };
  chain: Flight[];
  links: Dependency[];
  note: string;
}

type PerDeparture = Record<"D" | "M" | "R", LabelledValue>;

export interface AirportWindow {
  airport: string;
  counts: { incident: Record<string, LabelledValue> };
  total_excess_departure_delay_minutes: PerDeparture;
  excess_departure_delay_minutes_per_scheduled_departure: PerDeparture;
}

export interface ValidationDetail {
  record_id: string;
  variant: string;
  detail: string;
  positions: Record<"included" | "excluded", { airports_over_window: AirportWindow[]; reporting_airports: { rule: string | null; airports: string[] | null } }>;
}

// --- URL state --------------------------------------------------------------------------------------------------

export type ViewMode = "reporting" | "all";
export type Colour = "D" | "M" | "R";

export interface NetworkParams {
  view: ViewMode;
  colour: Colour;
  threshold: number;
  airport: string | null;
  edge: string | null;
  tail: string | null;
}

/** Edges with fewer rotation links than this are hidden; each view has its own default, and both are adjustable. */
export const DEFAULT_THRESHOLD: Record<ViewMode, number> = { reporting: 10, all: 5 };
export const DEFAULTS: NetworkParams = { view: "reporting", colour: "D", threshold: DEFAULT_THRESHOLD.reporting, airport: null, edge: null, tail: null };

type SearchParams = Record<string, string | string[] | undefined>;

function one(v: string | string[] | undefined): string | undefined {
  return Array.isArray(v) ? v[0] : v;
}

export function parseParams(sp: SearchParams): NetworkParams {
  const view: ViewMode = one(sp.view) === "all" ? "all" : "reporting";
  const c = one(sp.colour);
  const colour: Colour = c === "M" || c === "R" ? c : "D";
  const t = Number.parseInt(one(sp.threshold) ?? "", 10);
  const threshold = Number.isFinite(t) && t >= 1 && t <= 1000 ? t : DEFAULT_THRESHOLD[view];
  const code = (one(sp.airport) ?? "").toUpperCase();
  const tail = (one(sp.tail) ?? "").toUpperCase();
  const edge = one(sp.edge) ?? "";
  return {
    view,
    colour,
    threshold,
    airport: /^[A-Z0-9]{3}$/.test(code) ? code : null,
    edge: /^flow:[A-Z0-9]{3}>[A-Z0-9]{3}$/.test(edge) ? edge : null,
    tail: /^[A-Z0-9]{1,10}$/.test(tail) ? tail : null,
  };
}

/**
 * A link to the network view with some state changed. Default values are left out, so links stay short. Switching the
 * view resets the threshold to that view's default unless the change sets one.
 */
export function hrefWith(params: NetworkParams, change: Partial<NetworkParams> = {}): string {
  const switched = change.view !== undefined && change.view !== params.view && change.threshold === undefined;
  const p = { ...params, ...change, ...(switched ? { threshold: DEFAULT_THRESHOLD[change.view!] } : {}) };
  const q = new URLSearchParams();
  if (p.view !== DEFAULTS.view) q.set("view", p.view);
  if (p.colour !== DEFAULTS.colour) q.set("colour", p.colour);
  if (p.threshold !== DEFAULT_THRESHOLD[p.view]) q.set("threshold", String(p.threshold));
  if (p.airport) q.set("airport", p.airport);
  if (p.edge) q.set("edge", p.edge);
  if (p.tail) q.set("tail", p.tail);
  const s = q.toString();
  return s ? `/network?${s}` : "/network";
}

// --- loading --------------------------------------------------------------------------------------------------------

export interface NetworkPageData {
  network: ApiResult<Network>;
  validation: ApiResult<ValidationDetail> | null; // null when there is no validation list to find the baseline in
  validationList: ApiResult<ValidationList>;
  airport: ApiResult<AirportDetail> | null;
  tail: ApiResult<TailDetail> | null;
}

export async function loadNetworkPage(params: NetworkParams, fetcher: Fetcher = fetch, base: string = apiBaseUrl(), incidentId: string = INCIDENT_ID): Promise<NetworkPageData> {
  const id = encodeURIComponent(incidentId);
  const [network, validationList, airport, tail] = await Promise.all([
    apiGet<Network>(`/incidents/${id}/network?level=airport`, fetcher, base),
    apiGet<ValidationList>("/validation", fetcher, base),
    params.airport ? apiGet<AirportDetail>(`/incidents/${id}/network/airport/${encodeURIComponent(params.airport)}`, fetcher, base) : Promise.resolve(null),
    params.tail ? apiGet<TailDetail>(`/incidents/${id}/network/tail/${encodeURIComponent(params.tail)}`, fetcher, base) : Promise.resolve(null),
  ]);
  let validation: ApiResult<ValidationDetail> | null = null;
  if (validationList.kind === "ok") {
    const baseline = validationList.data.records.find((r) => r.variant === "baseline");
    if (baseline) validation = await apiGet<ValidationDetail>(`/validation/${encodeURIComponent(baseline.record_id)}?panels=false`, fetcher, base);
  }
  return { network, validation, validationList, airport, tail };
}

// --- projection ---------------------------------------------------------------------------------------------------

export type Region = "conus" | "alaska" | "hawaii" | "pacific" | "caribbean";

export const REGION_NAMES: Record<Region, string> = {
  conus: "Contiguous US",
  alaska: "Alaska",
  hawaii: "Hawaii",
  pacific: "Pacific (Guam, Saipan, American Samoa)",
  caribbean: "Caribbean (Puerto Rico, US Virgin Islands)",
};

export function regionOf(lat: number, lon: number): Region {
  if (lon > 100 || lat < 0) return "pacific";
  if (lat > 50) return "alaska";
  if (lat < 24 && lon < -150) return "hawaii";
  if (lat < 20 && lon > -68) return "caribbean";
  return "conus";
}

export const CANVAS = { width: 1000, height: 620 } as const;
const INSET_TOP = 488;
const PAD = 22;
const INSET_ORDER: Region[] = ["alaska", "hawaii", "pacific", "caribbean"];
const INSET_WEIGHT: Record<Region, number> = { conus: 0, alaska: 3, hawaii: 2, pacific: 2, caribbean: 2 };

export interface Box {
  region: Region;
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface Placed {
  iata: string;
  lat: number;
  lon: number;
}

/** Boxes for the regions present: the contiguous US on top (or the whole canvas), the others in an inset row. */
export function boxesFor(regions: Set<Region>): Box[] {
  const insets = INSET_ORDER.filter((r) => regions.has(r));
  if (insets.length === 0) return [{ region: "conus", x: 0, y: 0, w: CANVAS.width, h: CANVAS.height }];
  const boxes: Box[] = [];
  if (regions.has("conus")) boxes.push({ region: "conus", x: 0, y: 0, w: CANVAS.width, h: INSET_TOP - 8 });
  const total = insets.reduce((s, r) => s + INSET_WEIGHT[r], 0);
  const gap = 10;
  const usable = CANVAS.width - gap * (insets.length - 1);
  let x = 0;
  const top = regions.has("conus") ? INSET_TOP : 0;
  for (const r of insets) {
    const w = (usable * INSET_WEIGHT[r]) / total;
    boxes.push({ region: r, x, y: top, w, h: CANVAS.height - top });
    x += w + gap;
  }
  return boxes;
}

/** Fit points into one box: equirectangular, x scaled by the cosine of the mean latitude, north up, aspect kept. */
export function fit(points: Placed[], box: { x: number; y: number; w: number; h: number }, pad: number, top = 0): Map<string, { x: number; y: number }> {
  const out = new Map<string, { x: number; y: number }>();
  if (points.length === 0) return out;
  const meanLat = points.reduce((s, p) => s + p.lat, 0) / points.length;
  const k = Math.cos((meanLat * Math.PI) / 180);
  const xy = points.map((p) => ({ iata: p.iata, px: (p.lon > 0 ? p.lon - 360 : p.lon) * k, py: -p.lat }));
  const minX = Math.min(...xy.map((q) => q.px));
  const maxX = Math.max(...xy.map((q) => q.px));
  const minY = Math.min(...xy.map((q) => q.py));
  const maxY = Math.max(...xy.map((q) => q.py));
  const dx = maxX - minX;
  const dy = maxY - minY;
  const scale = Math.min(dx > 0 ? (box.w - 2 * pad) / dx : Infinity, dy > 0 ? (box.h - 2 * pad - top) / dy : Infinity);
  const s = Number.isFinite(scale) ? scale : 0;
  const cx = box.x + box.w / 2;
  const cy = box.y + top + (box.h - top) / 2;
  for (const q of xy) out.set(q.iata, { x: cx + (q.px - (minX + maxX) / 2) * s, y: cy + (q.py - (minY + maxY) / 2) * s });
  return out;
}

/** Every point projected into its region's box. */
export function project(points: Placed[]): { positions: Map<string, { x: number; y: number; region: Region }>; boxes: Box[] } {
  const byRegion = new Map<Region, Placed[]>();
  for (const p of points) {
    const r = regionOf(p.lat, p.lon);
    byRegion.set(r, [...(byRegion.get(r) ?? []), p]);
  }
  const boxes = boxesFor(new Set(byRegion.keys()));
  const positions = new Map<string, { x: number; y: number; region: Region }>();
  for (const box of boxes) {
    const fitted = fit(byRegion.get(box.region) ?? [], box, box.region === "conus" ? PAD : PAD * 0.8, 14);
    for (const [iata, p] of fitted) positions.set(iata, { ...p, region: box.region });
  }
  return { positions, boxes };
}

// --- colour scales ------------------------------------------------------------------------------------------------

export interface Bin {
  lo: number | null; // null: open below
  hi: number | null; // null: open above
  colour: string;
}

export interface Scale {
  kind: "sequential" | "diverging";
  bins: Bin[];
}

/**
 * D and M per scheduled departure: one sequential scale, dark to bright cyan, in clearly separated lightness steps
 * (CIE L* about 14 apart). Amber and red stay reserved for warnings.
 */
export const SEQUENTIAL: Scale = {
  kind: "sequential",
  bins: [
    { lo: null, hi: 0, colour: "#0e3440" },
    { lo: 0, hi: 15, colour: "#105a6b" },
    { lo: 15, hi: 30, colour: "#0f8298" },
    { lo: 30, hi: 60, colour: "#21abc4" },
    { lo: 60, hi: 100, colour: "#5fd3e6" },
    { lo: 100, hi: null, colour: "#bff3fb" },
  ],
};

/**
 * R per scheduled departure (observed excess not reproduced): a diverging scale centred on 0. Positive R (the model
 * reproduces less than observed) is pink, from the residual family; negative R (the model gives more) is blue-violet.
 */
export const DIVERGING: Scale = {
  kind: "diverging",
  bins: [
    { lo: null, hi: -30, colour: "#3f45a8" },
    { lo: -30, hi: -10, colour: "#6a70d6" },
    { lo: -10, hi: -2, colour: "#a3a7ec" },
    { lo: -2, hi: 2, colour: "#c2c8d4" },
    { lo: 2, hi: 10, colour: "#f3a9d2" },
    { lo: 10, hi: 30, colour: "#e06aac" },
    { lo: 30, hi: null, colour: "#a83a86" },
  ],
};

export const UNDEFINED_FILL = "#4b5368";

export function scaleFor(colour: Colour): Scale {
  return colour === "R" ? DIVERGING : SEQUENTIAL;
}

export function binOf(value: number | null, scale: Scale = SEQUENTIAL): number | null {
  if (value === null || Number.isNaN(value)) return null;
  const i = scale.bins.findIndex((b) => (b.lo === null || value >= b.lo) && (b.hi === null || value < b.hi));
  return i < 0 ? null : i;
}

export function fillFor(value: number | null, scale: Scale = SEQUENTIAL): string {
  const i = binOf(value, scale);
  return i === null ? UNDEFINED_FILL : (scale.bins[i]?.colour ?? UNDEFINED_FILL);
}

// --- labels ---------------------------------------------------------------------------------------------------------

export interface LabelPlacement {
  x: number; // text anchor point (middle of the text), baseline-adjusted by the renderer
  y: number;
  leader: { x1: number; y1: number; x2: number; y2: number } | null;
}

/**
 * Airport codes are drawn at least 11 CSS px tall. The canvases scale to their containers (no fixed or minimum width),
 * and SVG text scales with them, so the font size in viewBox units follows the rendered width: the canvas measures
 * itself and asks `labelFont` for the size that keeps codes at 11 CSS px or more, never below `LABEL_FONT`. Before the
 * first measurement (the server render) the font assumes the narrowest container a 1024 to 1920 px window gives the
 * canvas: the shell is at most 1200 px wide, the inspector takes 300 px and the zoom inset a quarter of the rest.
 */
export const MIN_LABEL_PX = 11;
export const LABEL_FONT = { main: 14, zoom: 13 } as const; // viewBox units, the smallest ever used
export const ASSUMED_WIDTH = { main: 540, zoom: 200 } as const; // CSS px, before the canvas is measured

/** Words greedily packed into lines no wider than `maxWidth` (viewBox units, by `labelSize`); a word longer than that gets its own line. */
export function wrapText(text: string, font: number, maxWidth: number): string[] {
  const lines: string[] = [];
  for (const word of text.split(/\s+/).filter(Boolean)) {
    const last = lines.at(-1);
    if (last !== undefined && labelSize(`${last} ${word}`, font).w <= maxWidth) lines[lines.length - 1] = `${last} ${word}`;
    else lines.push(word);
  }
  return lines;
}

/** The box a label occupies, in viewBox units: monospace characters about 0.62 em wide, line 1.2 em tall. */
export function labelSize(text: string, font: number): { w: number; h: number } {
  return { w: text.length * font * 0.62 + 4, h: font * 1.2 };
}
const DIRECTIONS: [number, number][] = [[0, -1], [1, 0], [0, 1], [-1, 0], [1, -1], [1, 1], [-1, 1], [-1, -1]];
const GAPS = [3, 12, 22, 34];

interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

function rectsOverlap(a: Rect, b: Rect): boolean {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}

function circleHitsRect(cx: number, cy: number, r: number, b: Rect): boolean {
  const nx = Math.max(b.x, Math.min(cx, b.x + b.w));
  const ny = Math.max(b.y, Math.min(cy, b.y + b.h));
  return (cx - nx) ** 2 + (cy - ny) ** 2 < r * r;
}

/**
 * Greedy placement, biggest airports first: each label tries eight directions at growing distances and takes the first
 * spot that overlaps no placed label, no airport and no canvas edge. A label moved away from its airport gets a leader
 * line. A label with no free spot is not drawn (the hover card and the tables still name the airport).
 */
export function placeLabels(
  nodes: { iata: string; x: number; y: number; r: number }[],
  wanted: Set<string>,
  bounds: Rect,
  avoid: Rect[] = [],
  font: number = LABEL_FONT.main,
): Map<string, LabelPlacement> {
  const placed: Rect[] = [...avoid];
  const out = new Map<string, LabelPlacement>();
  const order = nodes.filter((n) => wanted.has(n.iata)).sort((a, b) => b.r - a.r || a.iata.localeCompare(b.iata));
  for (const n of order) {
    const { w, h: LABEL_H } = labelSize(n.iata, font);
    let done = false;
    for (const gap of GAPS) {
      for (const [dx, dy] of DIRECTIONS) {
        const cx = n.x + dx * (n.r + gap + w / 2);
        const cy = n.y + dy * (n.r + gap + LABEL_H / 2);
        const rect = { x: cx - w / 2, y: cy - LABEL_H / 2, w, h: LABEL_H };
        if (rect.x < bounds.x || rect.y < bounds.y || rect.x + rect.w > bounds.x + bounds.w || rect.y + rect.h > bounds.y + bounds.h) continue;
        if (placed.some((p) => rectsOverlap(p, rect))) continue;
        if (nodes.some((m) => circleHitsRect(m.x, m.y, m.r + 1, rect))) continue;
        placed.push(rect);
        let leader: LabelPlacement["leader"] = null;
        if (gap > GAPS[0]!) {
          const len = Math.hypot(cx - n.x, cy - n.y) || 1;
          const tx = Math.max(rect.x, Math.min(n.x, rect.x + rect.w));
          const ty = Math.max(rect.y, Math.min(n.y, rect.y + rect.h));
          leader = { x1: n.x + ((cx - n.x) / len) * n.r, y1: n.y + ((cy - n.y) / len) * n.r, x2: tx, y2: ty };
        }
        out.set(n.iata, { x: cx, y: cy, leader });
        done = true;
        break;
      }
      if (done) break;
    }
  }
  return out;
}

// --- the drawn model ----------------------------------------------------------------------------------------------

export interface ViewNode {
  iata: string;
  x: number;
  y: number;
  r: number;
  lat: number;
  lon: number;
  region: Region;
  reporting: boolean;
  scheduled: LabelledValue;
  unknown: LabelledValue;
  cancelled: LabelledValue;
  value: LabelledValue; // the coloured quantity (D, M or R per scheduled departure), labelled
  d: LabelledValue;
  m: LabelledValue;
  rv: LabelledValue;
  fill: string;
}

export interface ViewEdge {
  id: string;
  source: string;
  target: string;
  rotations: number;
  flights: number;
  path: string;
  width: number;
}

export interface Zoom {
  name: string;
  width: number;
  height: number;
  outline: Rect; // where the zoomed area is on the main canvas
  nodes: (ViewNode & { zx: number; zy: number; zr: number })[];
  edges: (ViewEdge & { zpath: string; zwidth: number })[];
  labels: Record<string, LabelPlacement>;
  labelFont: number;
}

export interface ViewModel {
  nodes: ViewNode[];
  edges: ViewEdge[];
  boxes: Box[];
  labels: Record<string, LabelPlacement>;
  /** The airports that get a main-canvas label when there is room, and the font `labels` was placed with. */
  labelWanted: string[];
  labelFont: number;
  zoom: Zoom | null;
  unplaced: { iata: string; note: string }[];
  reportingSource: "validation" | "computed";
  reporting: string[];
  shownBeforeThreshold: number;
  hiddenBelowThreshold: number;
  colouredBy: Colour;
}

/** The Northeast corridor (Washington to Boston), enlarged in its own inset. */
export const NORTHEAST = { name: "Northeast", latMin: 38.3, latMax: 43.2, lonMin: -78.2, lonMax: -70.3 } as const;
export const ZOOM_SIZE = { width: 360, height: 300 } as const;

/** The label font (viewBox units) for a canvas drawn `renderedWidth` CSS px wide, in steps of 0.5. */
export function labelFont(kind: "main" | "zoom", renderedWidth: number | null): number {
  const viewWidth = kind === "main" ? CANVAS.width : ZOOM_SIZE.width;
  const width = renderedWidth && renderedWidth > 0 ? renderedWidth : ASSUMED_WIDTH[kind];
  return Math.max(LABEL_FONT[kind], Math.ceil(((MIN_LABEL_PX * viewWidth) / width) * 2) / 2);
}
const ZOOM_BOX: Rect = { x: 0, y: 0, w: ZOOM_SIZE.width, h: ZOOM_SIZE.height };
const CANVAS_BOX: Rect = { x: 0, y: 0, w: CANVAS.width, h: CANVAS.height };

export function inNortheast(lat: number, lon: number): boolean {
  return lat >= NORTHEAST.latMin && lat <= NORTHEAST.latMax && lon >= NORTHEAST.lonMin && lon <= NORTHEAST.lonMax;
}

const UNDEFINED: Record<Colour, LabelledValue> = {
  D: { value: null, label: "attributed_data", unit: "minutes per scheduled departure" },
  M: { value: null, label: "attributed_model", unit: "minutes per scheduled departure" },
  R: { value: null, label: "residual", unit: "minutes per scheduled departure" },
};

/** The busiest airports on the incident day, the same rule the config states (ties by code). */
export function busiest(nodes: NetworkNode[], n: number): string[] {
  return [...nodes]
    .sort((a, b) => (b.scheduled_departures.value ?? 0) - (a.scheduled_departures.value ?? 0) || a.iata.localeCompare(b.iata))
    .slice(0, n)
    .map((x) => x.iata)
    .sort();
}

export function edgePath(a: { x: number; y: number }, b: { x: number; y: number }): string {
  const mx = (a.x + b.x) / 2;
  const my = (a.y + b.y) / 2;
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  // Bend to the right of the direction of travel, so A to B and B to A are two separate curves.
  const cx = mx - dy * 0.12;
  const cy = my + dx * 0.12;
  return `M${a.x.toFixed(1)},${a.y.toFixed(1)} Q${cx.toFixed(1)},${cy.toFixed(1)} ${b.x.toFixed(1)},${b.y.toFixed(1)}`;
}

function buildZoom(nodes: ViewNode[], edges: ViewEdge[], params: NetworkParams): Zoom | null {
  const inside = nodes.filter((n) => n.region === "conus" && inNortheast(n.lat, n.lon));
  if (inside.length < 2) return null;
  const pad = 26;
  const fitted = fit(inside.map((n) => ({ iata: n.iata, lat: n.lat, lon: n.lon })), ZOOM_BOX, pad);
  const grow = params.view === "reporting" ? 1.0 : 1.3;
  const zn = inside.map((n) => ({ ...n, zx: fitted.get(n.iata)!.x, zy: fitted.get(n.iata)!.y, zr: Math.max(3, n.r * grow) }));
  const at = new Map(zn.map((n) => [n.iata, n]));
  const ze = edges
    .filter((e) => at.has(e.source) && at.has(e.target))
    .map((e) => ({ ...e, zpath: edgePath({ x: at.get(e.source)!.zx, y: at.get(e.source)!.zy }, { x: at.get(e.target)!.zx, y: at.get(e.target)!.zy }), zwidth: e.width }));
  const xs = inside.map((n) => n.x);
  const ys = inside.map((n) => n.y);
  const m = 10;
  const outline = { x: Math.min(...xs) - m, y: Math.min(...ys) - m, w: Math.max(...xs) - Math.min(...xs) + 2 * m, h: Math.max(...ys) - Math.min(...ys) + 2 * m };
  const font = labelFont("zoom", null);
  const zoom = { name: NORTHEAST.name, ...ZOOM_SIZE, outline, nodes: zn, edges: ze, labels: {}, labelFont: font };
  return { ...zoom, labels: zoomLabels(zoom, font) };
}

/** The zoom inset's labels at a given font: every airport in the inset, where there is room. */
export function zoomLabels(zoom: Pick<Zoom, "nodes">, font: number): Record<string, LabelPlacement> {
  const nodes = zoom.nodes.map((n) => ({ iata: n.iata, x: n.zx, y: n.zy, r: n.zr }));
  return Object.fromEntries(placeLabels(nodes, new Set(nodes.map((n) => n.iata)), ZOOM_BOX, [], font));
}

/** The main canvas's labels at a given font, kept clear of the zoom outline. */
export function mainLabels(model: Pick<ViewModel, "nodes" | "labelWanted" | "zoom">, font: number): Record<string, LabelPlacement> {
  return Object.fromEntries(placeLabels(model.nodes, new Set(model.labelWanted), CANVAS_BOX, model.zoom ? [model.zoom.outline] : [], font));
}

export function buildModel(network: Network, validation: ValidationDetail | null, params: NetworkParams): ViewModel {
  const perAirport = new Map<string, AirportWindow>();
  for (const a of validation?.positions.included.airports_over_window ?? []) perAirport.set(a.airport, a);
  const fromValidation = validation?.positions.included.reporting_airports.airports ?? null;
  const reporting = fromValidation ?? busiest(network.nodes, 30);
  const reportingSet = new Set(reporting);
  const scale = scaleFor(params.colour);

  const located = (n: NetworkNode) => n.location.lat?.value != null && n.location.lon?.value != null;
  const placed = network.nodes.filter(located);
  const unplaced = network.nodes.filter((n) => !located(n)).map((n) => ({ iata: n.iata, note: n.location.note ?? "no location" }));
  const visible = params.view === "reporting" ? placed.filter((n) => reportingSet.has(n.iata)) : placed;
  const { positions, boxes } = project(visible.map((n) => ({ iata: n.iata, lat: n.location.lat!.value!, lon: n.location.lon!.value! })));

  const maxSched = Math.max(1, ...visible.map((n) => n.scheduled_departures.value ?? 0));
  const rMax = params.view === "reporting" ? 22 : 15;
  const rMin = params.view === "reporting" ? 5 : 2.5;
  const nodes: ViewNode[] = visible.map((n) => {
    const p = positions.get(n.iata)!;
    const w = perAirport.get(n.iata)?.excess_departure_delay_minutes_per_scheduled_departure;
    const d = w?.D ?? UNDEFINED.D;
    const m = w?.M ?? UNDEFINED.M;
    const rv = w?.R ?? UNDEFINED.R;
    const value = params.colour === "D" ? d : params.colour === "M" ? m : rv;
    return {
      iata: n.iata, x: p.x, y: p.y, region: p.region, reporting: reportingSet.has(n.iata),
      lat: n.location.lat!.value!, lon: n.location.lon!.value!,
      r: rMin + (rMax - rMin) * Math.sqrt((n.scheduled_departures.value ?? 0) / maxSched),
      scheduled: n.scheduled_departures, unknown: n.position_unknown_departures, cancelled: n.cancelled_departures,
      value, d, m, rv, fill: fillFor(value.value, scale),
    };
  }); // fmt: skip

  const at = new Map(nodes.map((n) => [n.iata, n]));
  const candidates = network.edges.filter((e) => {
    const s = at.get(e.source.replace("airport:", ""));
    const t = at.get(e.target.replace("airport:", ""));
    return s && t && s !== t && (e.parameters.rotation_links.value ?? 0) > 0;
  });
  const kept = candidates.filter((e) => (e.parameters.rotation_links.value ?? 0) >= params.threshold);
  const maxRot = Math.max(1, ...kept.map((e) => e.parameters.rotation_links.value ?? 0));
  const edges: ViewEdge[] = kept
    .map((e) => {
      const source = e.source.replace("airport:", "");
      const target = e.target.replace("airport:", "");
      const rotations = e.parameters.rotation_links.value ?? 0;
      return {
        id: e.id, source, target, rotations, flights: e.parameters.scheduled_flights.value ?? 0,
        path: edgePath(at.get(source)!, at.get(target)!), width: 0.8 + 3.2 * (rotations / maxRot),
      };
    })
    .sort((a, b) => a.rotations - b.rotations || a.id.localeCompare(b.id)); // thick edges drawn last, on top

  const zoom = buildZoom(nodes, edges, params);
  const zoomed = new Set(zoom?.nodes.map((n) => n.iata) ?? []);
  // Main-canvas labels: the reporting airports (and the selected one) outside the zoomed area, which has its own labels.
  const wanted = new Set(nodes.filter((n) => (n.reporting || n.iata === params.airport) && !zoomed.has(n.iata)).map((n) => n.iata));
  const labelWanted = [...wanted].sort();
  const font = labelFont("main", null);
  return {
    nodes, edges, boxes, labels: mainLabels({ nodes, labelWanted, zoom }, font), labelWanted, labelFont: font, zoom, unplaced,
    reportingSource: fromValidation ? "validation" : "computed",
    reporting, shownBeforeThreshold: candidates.length, hiddenBelowThreshold: candidates.length - kept.length, colouredBy: params.colour,
  }; // fmt: skip
}
