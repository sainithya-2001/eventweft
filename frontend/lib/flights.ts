/**
 * Flight rows for the airport and tail tables. Shared by server and client components, so it holds no React code.
 *
 * Rows carry plain numbers; the label and unit of each column come once, as templates taken from the API's own labelled
 * values. That keeps the page small without the client deciding any label itself.
 */
import type { Flight } from "@/lib/network";
import type { LabelledValue } from "@/lib/types";

export const COMPONENTS = ["pre_t0_backlog", "rotation_wait", "outage_hold", "capacity_queue"] as const;
export type Component = (typeof COMPONENTS)[number];

export interface FlightRow {
  id: string;
  flight: string; // airline and number
  route: string;
  origin: string;
  dest: string;
  tail: string | null;
  sched: string;
  actual: string | null;
  observed: number | null; // observed departure delay, minutes
  sim: { start: string; delay: number | null; fixed: boolean; components: (number | null)[]; chain: string } | null;
  fate: string;
  status: string | null;
  reasons: string[];
  unknown: boolean;
}

export interface Templates {
  observed: Omit<LabelledValue, "value">;
  delay: Omit<LabelledValue, "value">;
  component: Omit<LabelledValue, "value">;
}

export function value(template: Omit<LabelledValue, "value">, v: number | null): LabelledValue {
  return { ...template, value: v };
}

function template(v: LabelledValue | undefined): Omit<LabelledValue, "value"> | undefined {
  return v ? { label: v.label, ...(v.unit !== undefined ? { unit: v.unit } : {}) } : undefined;
}

export function toRows(flights: Flight[]): { rows: FlightRow[]; templates: Templates | null } {
  let observed: Templates["observed"] | undefined;
  let delay: Templates["delay"] | undefined;
  let component: Templates["component"] | undefined;
  const rows = flights.map((f): FlightRow => {
    observed ??= template(f.observed_departure_delay);
    const out = f.simulated?.outage ?? null;
    if (out) {
      delay ??= template(out.departure_delay);
      component ??= template(out.components[COMPONENTS[0]]);
    }
    return {
      id: f.flight_id,
      flight: `${f.airline}${f.flight_number}`,
      route: `${f.origin} to ${f.dest}`,
      origin: f.origin,
      dest: f.dest,
      tail: f.tail,
      sched: f.sched_dep_utc,
      actual: f.actual_dep_utc,
      observed: f.observed_departure_delay.value,
      sim: out
        ? {
            start: out.sim_start_utc,
            delay: out.departure_delay.value,
            fixed: out.fixed_at_observed,
            components: COMPONENTS.map((c) => out.components[c]?.value ?? null),
            chain: out.chain_status,
          }
        : null,
      fate: f.fate,
      status: f.position_status,
      reasons: f.break_reasons,
      unknown: f.position_unknown,
    };
  });
  const templates = observed ? { observed, delay: delay ?? { label: "modelled", unit: "minutes" }, component: component ?? { label: "attributed_model", unit: "minutes" } } : null;
  return { rows, templates };
}

export function chainText(r: Pick<FlightRow, "fate" | "status" | "reasons"> & { sim: { chain: string } | null }): string {
  if (r.fate === "cancelled" || r.fate === "diverted") return `${r.fate}: removed from the runs`;
  const parts = [r.status ?? "none"];
  if (r.reasons.length) parts.push(`reason: ${r.reasons.join(", ")}`);
  if (r.sim?.chain) parts.push(`run: ${r.sim.chain}`);
  return parts.join("; ");
}

export type SortKey = "sched" | "flight" | "tail" | "observed" | "simulated" | Component | "status";

function sortValue(r: FlightRow, key: SortKey): number | string | null {
  switch (key) {
    case "sched":
      return r.sched;
    case "flight":
      return r.flight;
    case "tail":
      return r.tail;
    case "observed":
      return r.observed;
    case "simulated":
      return r.sim ? r.sim.delay : null;
    case "status":
      return r.status ?? r.fate;
    default:
      return r.sim ? (r.sim.components[COMPONENTS.indexOf(key)] ?? null) : null;
  }
}

/** Undefined values go last in both directions; ties keep flight-id order. */
export function compareRows(a: FlightRow, b: FlightRow, key: SortKey, dir: 1 | -1): number {
  const x = sortValue(a, key);
  const y = sortValue(b, key);
  if (x === null && y === null) return a.id.localeCompare(b.id);
  if (x === null) return 1;
  if (y === null) return -1;
  const c = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
  return c !== 0 ? c * dir : a.id.localeCompare(b.id);
}
