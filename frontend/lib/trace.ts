/**
 * Trace a flight (/trace): one flight's day end to end, built only from the API (or snapshot) responses that the
 * Dependency Network drill-down already reads: the incident and its claims, the airport's departures, and the aircraft's
 * rotation chain. Nothing here is typed in except the rule that picks the default flight.
 *
 * THE DEFAULT FLIGHT (`DEFAULT_RULE`, `chooseDefault`). With no `flight` in the URL, /trace shows one flight chosen from
 * the data by this rule, so the page is the same on every load and a reviewer can reproduce the choice:
 *
 *   1. Candidates are departures from ATL (the airport drill-down's `departures`) that
 *      - have fate "simulated" (they are in both runs; cancelled and diverted flights are not),
 *      - have a tail number and an observed departure (`actual_dep_utc`) and an observed delay,
 *      - are simulated in both runs with a start the model computed (`fixed_at_observed` false in both),
 *      - are scheduled to depart inside the selected ground-stop window (start inclusive, end exclusive), and
 *      - are held by it: `outage_hold` in the ground-stop run is above 0 (attributed_model).
 *   2. Candidates are ranked: Delta flights (airline "DL") before the rest, then earlier scheduled departure, then flight id.
 *   3. The first candidate whose aircraft has a multi-leg day wins: its rotation chain has at least `minLegs` legs, includes
 *      the flight, has no cancelled or diverted leg, and (for a Delta flight) every leg is a Delta flight, so the whole
 *      rotation is one Delta tail's day. Tails are loaded in ranked batches of `batch` until one qualifies.
 *
 * "Delta tail" means a tail that flies Delta (airline "DL") flights in the BTS record: BTS names the reporting carrier of
 * each flight, not the registration's operator. Other airlines are only used when no Delta flight qualifies.
 */
import { apiBaseUrl, apiGet, type ApiResult, type Fetcher } from "@/lib/api";
import { claimsBehind, findConflicts, supportingClaims, type Boundary, type Conflict } from "@/lib/evidence";
import { COMPONENTS, type Component } from "@/lib/flights";
import type { AirportDetail, Flight, Network, Simulated, TailDetail } from "@/lib/network";
import { numberWord } from "@/lib/hero";
import { INCIDENT_ID } from "@/lib/overview";
import type { Claim, Incident, LabelledValue } from "@/lib/types";

const MINUTE = 60_000;
const HOUR = 3_600_000;
const ms = (iso: string) => new Date(iso).getTime();
const iso = (t: number) => new Date(t).toISOString().replace(".000Z", "Z");

// --- the default flight -------------------------------------------------------------------------------------------

export const DEFAULT_RULE = { airport: "ATL", airline: "DL", minLegs: 4, batch: 8 } as const;

/** The rule in words, shown on the page next to the chosen flight. */
export const DEFAULT_RULE_TEXT: readonly string[] = [
  `Departures from ${DEFAULT_RULE.airport} in the airport drill-down that are simulated in both runs (not cancelled or diverted), with a tail number, an observed departure and an observed delay.`,
  "The model computes the start of the flight in both runs (it is not fixed at the observed departure).",
  "Scheduled to depart inside the selected ground-stop window, and held in the ground-stop run: outage_hold above zero.",
  `Delta flights (airline ${DEFAULT_RULE.airline}) first, then the earlier scheduled departure, then the flight id.`,
  `The first one whose aircraft has a rotation of at least ${numberWord(DEFAULT_RULE.minLegs)} legs that day, with no cancelled or diverted leg and, for a Delta flight, only Delta legs.`,
];

export interface Window {
  start: string;
  end: string;
}

export function windowOf(incident: Incident): Window | null {
  const sel = incident.ground_stop.selected;
  return sel.start_utc && sel.end_utc ? { start: sel.start_utc, end: sel.end_utc } : null;
}

function bothRuns(f: Flight): { outage: Simulated; no_outage: Simulated } | null {
  const out = f.simulated?.outage ?? null;
  const base = f.simulated?.no_outage ?? null;
  return out && base ? { outage: out, no_outage: base } : null;
}

/** Whether a departure meets the first part of the rule (the candidate test). */
export function isCandidate(f: Flight, w: Window): boolean {
  const runs = bothRuns(f);
  if (!runs || f.fate !== "simulated" || !f.tail || !f.actual_dep_utc || f.observed_departure_delay.value === null) return false;
  if (runs.outage.fixed_at_observed || runs.no_outage.fixed_at_observed) return false;
  const sched = ms(f.sched_dep_utc);
  if (sched < ms(w.start) || sched >= ms(w.end)) return false;
  return (runs.outage.components.outage_hold?.value ?? 0) > 0;
}

/** The candidates in rank order (the second part of the rule). */
export function rankCandidates(departures: Flight[], w: Window): Flight[] {
  const tier = (f: Flight) => (f.airline === DEFAULT_RULE.airline ? 0 : 1);
  return departures
    .filter((f) => isCandidate(f, w))
    .sort((a, b) => tier(a) - tier(b) || ms(a.sched_dep_utc) - ms(b.sched_dep_utc) || a.flight_id.localeCompare(b.flight_id));
}

/** Whether a candidate's aircraft has the multi-leg day the rule asks for (the third part of the rule). */
export function hasRotation(flight: Flight, tail: TailDetail): boolean {
  const chain = tail.chain;
  if (chain.length < DEFAULT_RULE.minLegs || !chain.some((l) => l.flight_id === flight.flight_id)) return false;
  if (chain.some((l) => l.fate === "cancelled" || l.fate === "diverted")) return false;
  return flight.airline !== DEFAULT_RULE.airline || chain.every((l) => l.airline === DEFAULT_RULE.airline);
}

export interface Chosen {
  flight: Flight;
  tail: ApiResult<TailDetail>;
}

/** The default flight, or null when no candidate qualifies. `loadTail` answers a tail's chain (the caller may cache). */
export async function chooseDefault(
  departures: Flight[],
  w: Window,
  loadTail: (tail: string) => Promise<ApiResult<TailDetail>>,
): Promise<Chosen | null> {
  const ranked = rankCandidates(departures, w);
  for (let i = 0; i < ranked.length; i += DEFAULT_RULE.batch) {
    const batch = ranked.slice(i, i + DEFAULT_RULE.batch);
    const tails = await Promise.all(batch.map((f) => loadTail(f.tail!)));
    for (let j = 0; j < batch.length; j++) {
      const tail = tails[j]!;
      if (tail.kind === "ok" && hasRotation(batch[j]!, tail.data)) return { flight: batch[j]!, tail };
    }
  }
  return null;
}

// --- URL state and loading ----------------------------------------------------------------------------------------

export interface TraceParams {
  airport: string;
  flight: string | null;
}

type SearchParams = Record<string, string | string[] | undefined>;

function one(v: string | string[] | undefined): string | undefined {
  return Array.isArray(v) ? v[0] : v;
}

/** `airport` is a three-character code; `flight` a flight id such as 20230111-DL0392-ATLDCA, whose first airport is its origin. */
export function parseTraceParams(sp: SearchParams): TraceParams {
  const flightRaw = (one(sp.flight) ?? "").toUpperCase();
  const flight = /^[0-9A-Z][0-9A-Z-]{5,39}$/.test(flightRaw) ? flightRaw : null;
  const code = (one(sp.airport) ?? "").toUpperCase();
  const fromFlight = flight ? /-([A-Z0-9]{3})[A-Z0-9]{3}$/.exec(flight)?.[1] : undefined;
  const airport = /^[A-Z0-9]{3}$/.test(code) ? code : (fromFlight ?? DEFAULT_RULE.airport);
  return { airport, flight };
}

export function traceHref(airport: string, flight: string | null): string {
  const q = new URLSearchParams({ airport });
  if (flight) q.set("flight", flight);
  return `/trace?${q.toString()}`;
}

export type How = "default" | "picked" | "none" | "unknown";

export interface TraceData {
  params: TraceParams;
  incident: ApiResult<Incident>;
  claims: ApiResult<Claim[]>;
  network: ApiResult<Network>;
  airport: ApiResult<AirportDetail>;
  tail: ApiResult<TailDetail> | null;
  /** The flight shown: `default` chosen by the rule, `picked` named in the URL, `none` (nothing chosen), `unknown` (named but not in the airport's departures). */
  how: How;
  flightId: string | null;
}

export async function loadTrace(params: TraceParams, fetcher: Fetcher = fetch, base: string = apiBaseUrl(), incidentId: string = INCIDENT_ID): Promise<TraceData> {
  const id = encodeURIComponent(incidentId);
  const [incident, claims, network, airport] = await Promise.all([
    apiGet<Incident>(`/incidents/${id}`, fetcher, base),
    apiGet<Claim[]>(`/incidents/${id}/claims`, fetcher, base),
    apiGet<Network>(`/incidents/${id}/network?level=airport`, fetcher, base),
    apiGet<AirportDetail>(`/incidents/${id}/network/airport/${encodeURIComponent(params.airport)}`, fetcher, base),
  ]);
  const cache = new Map<string, Promise<ApiResult<TailDetail>>>();
  const loadTail = (tail: string) => {
    let hit = cache.get(tail);
    if (!hit) {
      hit = apiGet<TailDetail>(`/incidents/${id}/network/tail/${encodeURIComponent(tail)}`, fetcher, base);
      cache.set(tail, hit);
    }
    return hit;
  };
  const none: TraceData = { params, incident, claims, network, airport, tail: null, how: "none", flightId: null };
  if (airport.kind !== "ok") return none;
  const departures = airport.data.departures;
  if (params.flight) {
    const f = departures.find((d) => d.flight_id === params.flight);
    if (!f) return { ...none, how: "unknown" };
    return { ...none, how: "picked", flightId: f.flight_id, tail: f.tail ? await loadTail(f.tail) : null };
  }
  const w = incident.kind === "ok" ? windowOf(incident.data) : null;
  if (params.airport === DEFAULT_RULE.airport && w) {
    const chosen = await chooseDefault(departures, w, loadTail);
    if (chosen) return { ...none, how: "default", flightId: chosen.flight.flight_id, tail: chosen.tail };
  }
  return none;
}

// --- the evidence card --------------------------------------------------------------------------------------------

export interface EvidenceReading {
  candidate: string;
  sourceId: string;
  wording: string;
  reading: string;
  note: string;
  /** The reading the model uses (equal to the selected window's boundary). */
  selected: boolean;
  claims: Claim[];
  /** Claims from other sources that state this reading's time and are about the same boundary (`supportingClaims`, as on the Evidence page). */
  supporting: Claim[];
}

export interface EvidenceModel {
  window: { start: string; end: string; minutes: number; classification: string; rationale: string };
  readings: Record<Boundary, EvidenceReading[]>;
  /** The boundaries whose candidate readings differ (today: the end, claims C02 and C04). */
  conflicts: Conflict[];
}

export function evidenceOf(incident: Incident, claims: Claim[]): EvidenceModel | null {
  const w = windowOf(incident);
  if (!w) return null;
  const sel = incident.ground_stop.selected;
  const readings = { start: [] as EvidenceReading[], end: [] as EvidenceReading[] };
  for (const boundary of ["start", "end"] as const) {
    for (const c of incident.ground_stop.candidates) {
      const b = c[boundary];
      if (!b) continue;
      readings[boundary].push({
        candidate: c.label,
        sourceId: c.source_id,
        wording: b.wording,
        reading: b.model_reading_utc,
        note: b.note,
        selected: b.model_reading_utc === (boundary === "start" ? w.start : w.end),
        claims: claimsBehind(c.source_id, b, claims),
        supporting: supportingClaims(c.source_id, b, claims, boundary),
      });
    }
  }
  return {
    window: { ...w, minutes: Math.round((ms(w.end) - ms(w.start)) / MINUTE), classification: sel.classification, rationale: sel.rationale },
    readings,
    conflicts: findConflicts(incident, claims),
  };
}

// --- the flight and its day ---------------------------------------------------------------------------------------

export interface Span {
  start: string;
  end: string;
}

export interface Leg {
  flight: Flight;
  isThis: boolean;
  /** The leg right after the traced flight in the rotation: where the carried-forward delay shows up. */
  isNext: boolean;
  route: string;
  scheduled: Span;
  observed: Span | null;
  simulated: { no_outage: Span | null; outage: Span | null };
  observedDelay: LabelledValue;
  simulatedDelay: { no_outage: LabelledValue | null; outage: LabelledValue | null };
}

export interface Axis {
  t0: number;
  t1: number;
  ticks: string[];
}

function spanOf(start: string | null | undefined, end: string | null | undefined): Span | null {
  return start && end ? { start, end } : null;
}

export function legOf(f: Flight, thisId: string): Leg {
  const out = f.simulated?.outage ?? null;
  const base = f.simulated?.no_outage ?? null;
  return {
    flight: f,
    isThis: f.flight_id === thisId,
    isNext: false,
    route: `${f.origin}\u2192${f.dest}`,
    scheduled: { start: f.sched_dep_utc, end: f.sched_arr_utc },
    observed: spanOf(f.actual_dep_utc, f.actual_arr_utc),
    simulated: { no_outage: base ? spanOf(base.sim_start_utc, base.sim_end_utc) : null, outage: out ? spanOf(out.sim_start_utc, out.sim_end_utc) : null },
    observedDelay: f.observed_departure_delay,
    simulatedDelay: { no_outage: base?.departure_delay ?? null, outage: out?.departure_delay ?? null },
  };
}

/** The chain in departure order, the one flight marked. */
export function legsOf(tail: TailDetail, thisId: string): Leg[] {
  const legs = [...tail.chain]
    .sort((a, b) => ms(a.sched_dep_utc) - ms(b.sched_dep_utc) || a.flight_id.localeCompare(b.flight_id))
    .map((f) => legOf(f, thisId));
  const i = legs.findIndex((l) => l.isThis);
  const next = i >= 0 ? legs[i + 1] : undefined;
  if (next) next.isNext = true;
  return legs;
}

// --- BTS delay-cause minutes --------------------------------------------------------------------------------------

/** The five BTS cause fields in the order the Mechanism panel lists them, with the name shown. */
export const CAUSES = [
  { key: "CarrierDelay", name: "Carrier" },
  { key: "WeatherDelay", name: "Weather" },
  { key: "NASDelay", name: "NAS" },
  { key: "SecurityDelay", name: "Security" },
  { key: "LateAircraftDelay", name: "Late aircraft" },
] as const;

export interface CauseMinutes {
  key: (typeof CAUSES)[number]["key"];
  name: string;
  /** The API's labelled value: not_attributed for carrier, weather and security; attributed_data for NAS and late aircraft. Null value: BTS left it empty. */
  value: LabelledValue;
}

/** A flight's five cause minutes as the API stored them, or null when the response has no `delay_causes`. */
export function causesOf(f: Flight): CauseMinutes[] | null {
  const causes = f.delay_causes;
  if (!causes) return null;
  return CAUSES.map((c) => ({ key: c.key, name: c.name, value: causes[c.key] ?? { value: null, label: "not_attributed", unit: "minutes" } }));
}

/**
 * The cause with the most minutes on the traced flight (ties go to the earlier cause in `CAUSES`), or null when the flight has
 * no cause minutes: BTS left every field empty, every field is 0, or the response carries no `delay_causes`.
 */
export function leadingCause(f: Flight): CauseMinutes | null {
  let best: CauseMinutes | null = null;
  for (const c of causesOf(f) ?? []) {
    if ((c.value.value ?? 0) > (best?.value.value ?? 0)) best = c;
  }
  return best;
}

/** Whether the flight is scheduled to depart inside the selected ground-stop window (start inclusive, end exclusive). */
export function scheduledInside(f: Flight, w: Window | null): boolean {
  return w !== null && ms(f.sched_dep_utc) >= ms(w.start) && ms(f.sched_dep_utc) < ms(w.end);
}

/**
 * The line under the cause table. Everything about this flight comes from the data: whether it was scheduled inside the
 * window, and the cause with the largest minutes. With no cause minutes the clause about this flight is left out. "yet"
 * is used when the largest cause is not one a ground stop would be expected under (Weather, NAS), "and" when it is.
 */
export function causeLine(f: Flight, w: Window | null): string {
  const cause = leadingCause(f);
  const expected = "ground stop can appear under Carrier, Weather or NAS.";
  const parts = ["Cause codes are reported by the airline and are not causal proof."];
  if (cause) {
    const connector = cause.key === "WeatherDelay" || cause.key === "NASDelay" ? "and" : "yet";
    const lead = scheduledInside(f, w) ? `This flight was scheduled inside the ground-stop window, ${connector} its` : "This flight's";
    parts.push(`${lead} delay is recorded under ${cause.name}; a ${expected}`);
  } else {
    parts.push(`A ${expected}`);
  }
  parts.push("Late aircraft on the next leg is the delay carried forward through the aircraft's rotation.");
  return parts.join(" ");
}
/** An axis in whole UTC hours that holds every drawn time and the ground-stop window, with a tick on each hour. */
export function axisOf(legs: Leg[], w: Window | null): Axis {
  const times: number[] = w ? [ms(w.start), ms(w.end)] : [];
  for (const l of legs) {
    for (const s of [l.scheduled, l.observed, l.simulated.no_outage, l.simulated.outage]) if (s) times.push(ms(s.start), ms(s.end));
  }
  if (times.length === 0) return { t0: 0, t1: HOUR, ticks: [] };
  const t0 = Math.floor(Math.min(...times) / HOUR) * HOUR;
  const t1 = Math.max(t0 + HOUR, Math.ceil(Math.max(...times) / HOUR) * HOUR);
  const ticks: string[] = [];
  for (let t = t0; t <= t1; t += HOUR) ticks.push(iso(t));
  return { t0, t1, ticks };
}

/** Position on the axis in percent, clamped to the axis. */
export function pct(axis: Axis, time: string): number {
  return Math.min(100, Math.max(0, ((ms(time) - axis.t0) / (axis.t1 - axis.t0)) * 100));
}
// --- the model card and the actuals card --------------------------------------------------------------------------

export interface RunComponents {
  run: "no_outage" | "outage";
  /** The simulated departure delay (modelled). */
  total: LabelledValue;
  parts: { key: Component; value: LabelledValue }[];
  /** The four components added up (attributed_model). */
  sum: LabelledValue;
  /** Whether the sum equals the total; false for a flight whose start is fixed at the observed departure. */
  sumMatches: boolean;
  fixed: boolean;
  start: string;
  chain: string;
}

const round6 = (n: number) => Math.round(n * 1e6) / 1e6;

export function runOf(run: "no_outage" | "outage", sim: Simulated | null): RunComponents | null {
  if (!sim) return null;
  const parts = COMPONENTS.map((key) => ({ key, value: sim.components[key] ?? { value: null, label: "attributed_model", unit: "minutes" } }));
  const known = parts.every((p) => p.value.value !== null);
  const sum = round6(parts.reduce((s, p) => s + (p.value.value ?? 0), 0));
  const total = sim.departure_delay;
  return {
    run,
    total,
    parts,
    sum: { value: known ? sum : null, label: "attributed_model", unit: "minutes" },
    sumMatches: known && total.value !== null && Math.abs(sum - total.value) < 1e-6,
    fixed: sim.fixed_at_observed,
    start: sim.sim_start_utc,
    chain: sim.chain_status,
  };
}

/** Share of the widest total, in percent: the two runs' bars use one scale so they compare directly. */
export function barScale(runs: (RunComponents | null)[]): number {
  return Math.max(1e-9, ...runs.map((r) => Math.max(r?.total.value ?? 0, r?.sum.value ?? 0)));
}

/** R = observed minus simulated, as the validation does (positive: the model departs the flight earlier than observed). */
export function residualOf(observed: LabelledValue, simulated: LabelledValue | null): LabelledValue {
  const value = observed.value !== null && simulated?.value != null ? Math.round((observed.value - simulated.value) * 100) / 100 : null;
  return { value, label: "residual", unit: "minutes" };
}
