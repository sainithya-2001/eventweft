/**
 * Dependency Network data (requirement 11.3 and 11.4, design 10.3).
 *
 * Airports are placed by latitude and longitude from airportsdata (served by the API) on a plain equirectangular canvas,
 * with no map tiles. Airports outside the contiguous US go into insets (Alaska, Hawaii, Pacific, Caribbean). An airport
 * airportsdata does not list has no location and is listed as not placed.
 *
 * Node colour is D or M per scheduled departure over the summary window, from the baseline validation record's
 * per-airport totals (the committed bundle, so it works on a fresh clone). Node size is scheduled departures. Edges are
 * the aircraft-flow edges with at least one rotation link; width is the number of rotation links.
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
  location: { lat: LabelledValue | null; lon: LabelledValue | null; source: string; note?: string };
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

type PerDeparture = Record<"D" | "M", LabelledValue>;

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
export type Colour = "D" | "M";

export interface NetworkParams {
  view: ViewMode;
  colour: Colour;
  threshold: number;
  airport: string | null;
  edge: string | null;
  tail: string | null;
}

export const DEFAULT_THRESHOLD = 5;
export const DEFAULTS: NetworkParams = { view: "reporting", colour: "D", threshold: DEFAULT_THRESHOLD, airport: null, edge: null, tail: null };

type SearchParams = Record<string, string | string[] | undefined>;

function one(v: string | string[] | undefined): string | undefined {
  return Array.isArray(v) ? v[0] : v;
}

export function parseParams(sp: SearchParams): NetworkParams {
  const view = one(sp.view) === "all" ? "all" : "reporting";
  const colour = one(sp.colour) === "M" ? "M" : "D";
  const t = Number.parseInt(one(sp.threshold) ?? "", 10);
  const threshold = Number.isFinite(t) && t >= 1 && t <= 1000 ? t : DEFAULT_THRESHOLD;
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

/** A link to the network view with some state changed. Default values are left out, so links stay short. */
export function hrefWith(params: NetworkParams, change: Partial<NetworkParams> = {}): string {
  const p = { ...params, ...change };
  const q = new URLSearchParams();
  if (p.view !== DEFAULTS.view) q.set("view", p.view);
  if (p.colour !== DEFAULTS.colour) q.set("colour", p.colour);
  if (p.view === "all" && p.threshold !== DEFAULTS.threshold) q.set("threshold", String(p.threshold));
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

/** Equirectangular, with x scaled by the cosine of the region's mean latitude, fitted into each region's box. */
export function project(points: Placed[]): { positions: Map<string, { x: number; y: number; region: Region }>; boxes: Box[] } {
  const byRegion = new Map<Region, Placed[]>();
  for (const p of points) {
    const r = regionOf(p.lat, p.lon);
    byRegion.set(r, [...(byRegion.get(r) ?? []), p]);
  }
  const boxes = boxesFor(new Set(byRegion.keys()));
  const positions = new Map<string, { x: number; y: number; region: Region }>();
  for (const box of boxes) {
    const group = byRegion.get(box.region) ?? [];
    if (group.length === 0) continue;
    const meanLat = group.reduce((s, p) => s + p.lat, 0) / group.length;
    const k = Math.cos((meanLat * Math.PI) / 180);
    const xy = group.map((p) => ({ iata: p.iata, px: (p.lon > 0 ? p.lon - 360 : p.lon) * k, py: -p.lat }));
    const minX = Math.min(...xy.map((q) => q.px));
    const maxX = Math.max(...xy.map((q) => q.px));
    const minY = Math.min(...xy.map((q) => q.py));
    const maxY = Math.max(...xy.map((q) => q.py));
    const pad = box.region === "conus" ? PAD : PAD * 0.8;
    const dx = maxX - minX;
    const dy = maxY - minY;
    const scale = Math.min(dx > 0 ? (box.w - 2 * pad) / dx : Infinity, dy > 0 ? (box.h - 2 * pad - 14) / dy : Infinity);
    const s = Number.isFinite(scale) ? scale : 0;
    const cx = box.x + box.w / 2;
    const cy = box.y + 14 + (box.h - 14) / 2;
    for (const q of xy) {
      positions.set(q.iata, {
        x: cx + (q.px - (minX + maxX) / 2) * s,
        y: cy + (q.py - (minY + maxY) / 2) * s,
        region: box.region,
      });
    }
  }
  return { positions, boxes };
}

// --- colour ---------------------------------------------------------------------------------------------------------

export interface Bin {
  lo: number | null; // null: open below
  hi: number | null; // null: open above
  colour: string;
}

/** Shared by D and M, so the two colourings can be compared. Minutes per scheduled departure over the summary window. */
export const BINS: Bin[] = [
  { lo: null, hi: 0, colour: "#a99cf0" },
  { lo: 0, hi: 15, colour: "#3a72a8" },
  { lo: 15, hi: 30, colour: "#4a95c8" },
  { lo: 30, hi: 60, colour: "#6cbfe0" },
  { lo: 60, hi: 100, colour: "#a5e2f0" },
  { lo: 100, hi: null, colour: "#e8fafd" },
];
export const UNDEFINED_FILL = "#4b5368";

export function binOf(value: number | null): number | null {
  if (value === null || Number.isNaN(value)) return null;
  const i = BINS.findIndex((b) => (b.lo === null || value >= b.lo) && (b.hi === null || value < b.hi));
  return i < 0 ? null : i;
}

export function fillFor(value: number | null): string {
  const i = binOf(value);
  return i === null ? UNDEFINED_FILL : (BINS[i]?.colour ?? UNDEFINED_FILL);
}

// --- the drawn model ----------------------------------------------------------------------------------------------

export interface ViewNode {
  iata: string;
  x: number;
  y: number;
  r: number;
  region: Region;
  reporting: boolean;
  scheduled: LabelledValue;
  unknown: LabelledValue;
  cancelled: LabelledValue;
  value: LabelledValue; // D or M per scheduled departure, labelled
  d: LabelledValue;
  m: LabelledValue;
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

export interface ViewModel {
  nodes: ViewNode[];
  edges: ViewEdge[];
  boxes: Box[];
  unplaced: { iata: string; note: string }[];
  reportingSource: "validation" | "computed";
  reporting: string[];
  hiddenBelowThreshold: number;
  colouredBy: Colour;
}

const UNDEFINED_D: LabelledValue = { value: null, label: "attributed_data", unit: "minutes per scheduled departure" };
const UNDEFINED_M: LabelledValue = { value: null, label: "attributed_model", unit: "minutes per scheduled departure" };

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

export function buildModel(network: Network, validation: ValidationDetail | null, params: NetworkParams): ViewModel {
  const perAirport = new Map<string, AirportWindow>();
  for (const a of validation?.positions.included.airports_over_window ?? []) perAirport.set(a.airport, a);
  const fromValidation = validation?.positions.included.reporting_airports.airports ?? null;
  const reporting = fromValidation ?? busiest(network.nodes, 30);
  const reportingSet = new Set(reporting);

  const placed = network.nodes.filter((n) => n.location.lat?.value != null && n.location.lon?.value != null);
  const unplaced = network.nodes
    .filter((n) => !(n.location.lat?.value != null && n.location.lon?.value != null))
    .map((n) => ({ iata: n.iata, note: n.location.note ?? "no location" }));
  const visible = params.view === "reporting" ? placed.filter((n) => reportingSet.has(n.iata)) : placed;
  const { positions, boxes } = project(visible.map((n) => ({ iata: n.iata, lat: n.location.lat!.value!, lon: n.location.lon!.value! })));

  const maxSched = Math.max(1, ...visible.map((n) => n.scheduled_departures.value ?? 0));
  const rMax = params.view === "reporting" ? 22 : 15;
  const rMin = params.view === "reporting" ? 5 : 2.5;
  const nodes: ViewNode[] = visible.map((n) => {
    const p = positions.get(n.iata)!;
    const w = perAirport.get(n.iata)?.excess_departure_delay_minutes_per_scheduled_departure;
    const d = w?.D ?? UNDEFINED_D;
    const m = w?.M ?? UNDEFINED_M;
    const value = params.colour === "D" ? d : m;
    return {
      iata: n.iata, x: p.x, y: p.y, region: p.region, reporting: reportingSet.has(n.iata),
      r: rMin + (rMax - rMin) * Math.sqrt((n.scheduled_departures.value ?? 0) / maxSched),
      scheduled: n.scheduled_departures, unknown: n.position_unknown_departures, cancelled: n.cancelled_departures,
      value, d, m, fill: fillFor(value.value),
    };
  }); // fmt: skip

  const at = new Map(nodes.map((n) => [n.iata, n]));
  const candidates = network.edges.filter((e) => {
    const s = at.get(e.source.replace("airport:", ""));
    const t = at.get(e.target.replace("airport:", ""));
    return s && t && s !== t && (e.parameters.rotation_links.value ?? 0) > 0;
  });
  const kept = params.view === "all" ? candidates.filter((e) => (e.parameters.rotation_links.value ?? 0) >= params.threshold) : candidates;
  const maxRot = Math.max(1, ...kept.map((e) => e.parameters.rotation_links.value ?? 0));
  const edges: ViewEdge[] = kept
    .map((e) => {
      const source = e.source.replace("airport:", "");
      const target = e.target.replace("airport:", "");
      const rotations = e.parameters.rotation_links.value ?? 0;
      return {
        id: e.id, source, target, rotations, flights: e.parameters.scheduled_flights.value ?? 0,
        path: edgePath(at.get(source)!, at.get(target)!), width: 0.6 + 3.4 * (rotations / maxRot),
      };
    })
    .sort((a, b) => a.rotations - b.rotations || a.id.localeCompare(b.id)); // thick edges drawn last, on top
  return {
    nodes, edges, boxes, unplaced,
    reportingSource: fromValidation ? "validation" : "computed",
    reporting, hiddenBelowThreshold: candidates.length - kept.length, colouredBy: params.colour,
  }; // fmt: skip
}
