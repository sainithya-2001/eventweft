/**
 * Trace a flight (/trace), from the committed snapshot (the same responses the Dependency Network drill-down reads).
 * The default flight must be the one the documented rule picks, the four delay components must add up to the simulated
 * delay, every number must carry its label, the text must use no causal words, and nothing may force the page wider than
 * a 360 px screen. jsdom does no layout, so overflow is checked structurally here (every table in a scroll container, the
 * timeline inside a scrolling wrapper, no fixed widths elsewhere); a real browser check at 360, 1024 and 1920 px is part
 * of the release check.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { gunzipSync } from "node:zlib";
import { cleanup, render, screen, within } from "@testing-library/react";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Nav } from "@/components/Nav";
import { TraceView } from "@/components/trace/TraceView";
import type { ApiResult } from "@/lib/api";
import { supportingClaims } from "@/lib/evidence";
import type { AirportDetail, Flight, Simulated, TailDetail } from "@/lib/network";
import { readManifest, snapshotFetcher } from "@/lib/snapshot";
import {
  axisOf,
  causeLine,
  chooseDefault,
  DEFAULT_RULE,
  hasRotation,
  isCandidate,
  leadingCause,
  legsOf,
  loadTrace,
  parseTraceParams,
  pct,
  rankCandidates,
  residualOf,
  runOf,
  scheduledInside,
  windowOf,
  type TraceData,
  type Window,
} from "@/lib/trace";
import type { Claim, Incident } from "@/lib/types";
import { unlabelledValues } from "./label-rules";
import { BASE } from "./recorded";

// These tests render whole pages and read thousands of snapshot files: on a busy machine they can pass 5 s, vitest's default.
// The longer limit is for this file only; the global timeout is unchanged (vitest.config.mts).
vi.setConfig({ testTimeout: 30_000 });

const connection = vi.hoisted(() => vi.fn(async () => {}));
vi.mock("next/server", () => ({ connection }));
const pathname = vi.hoisted(() => ({ value: "/trace" }));
vi.mock("next/navigation", () => ({ usePathname: () => pathname.value }));

const SNAPSHOT = join(__dirname, "..", "public", "snapshot");
const INCIDENT_PATH = "incidents/faa-notam-2023-01-11";
const CAUSAL = /\b(caus\w*|because|due to|led to|lead to|resulted in|results? from|blam\w*|responsible for|triggered)\b/i;

function snapshotJson<T>(path: string): T {
  return JSON.parse(gunzipSync(readFileSync(join(SNAPSHOT, `${path}.json.gz`))).toString("utf-8")) as T;
}

const incident = snapshotJson<Incident>(INCIDENT_PATH);
const WINDOW = windowOf(incident)!;
const atl = snapshotJson<AirportDetail>(`${INCIDENT_PATH}/network/airport/ATL`);
const ms = (iso: string) => new Date(iso).getTime();
const tailOf = (tail: string) => snapshotJson<TailDetail>(`${INCIDENT_PATH}/network/tail/${tail}`);

afterEach(() => cleanup());

// The snapshot files do not change while the tests run, so each distinct request is loaded once.
const loaded = new Map<string, Promise<TraceData>>();
const load = (sp: Record<string, string> = {}): Promise<TraceData> => {
  const key = JSON.stringify(sp);
  let hit = loaded.get(key);
  if (!hit) {
    hit = loadTrace(parseTraceParams(sp), snapshotFetcher(SNAPSHOT), BASE);
    loaded.set(key, hit);
  }
  return hit;
};

// --- the default flight -------------------------------------------------------------------------------------------

describe("the default flight", () => {
  /** The rule written out again from its documentation, independent of lib/trace.ts. */
  function byTheDocumentedRule(): Flight {
    const held = atl.departures.filter((f) => {
      const o = f.simulated?.outage;
      const n = f.simulated?.no_outage;
      return (
        f.fate === "simulated" && f.tail && f.actual_dep_utc && f.observed_departure_delay.value !== null && o && n &&
        !o.fixed_at_observed && !n.fixed_at_observed &&
        f.sched_dep_utc >= WINDOW.start && f.sched_dep_utc < WINDOW.end &&
        o.components.outage_hold!.value! > 0
      ); // fmt: skip
    });
    const order = [...held].sort((a, b) => Number(a.airline !== "DL") - Number(b.airline !== "DL") || a.sched_dep_utc.localeCompare(b.sched_dep_utc) || a.flight_id.localeCompare(b.flight_id));
    for (const f of order) {
      const chain = tailOf(f.tail!).chain;
      const removed = chain.some((l) => l.fate === "cancelled" || l.fate === "diverted");
      const deltaOnly = chain.every((l) => l.airline === "DL");
      if (chain.length >= 4 && chain.some((l) => l.flight_id === f.flight_id) && !removed && (f.airline !== "DL" || deltaOnly)) return f;
    }
    throw new Error("no flight meets the rule");
  }

  it("is the flight the documented rule picks from the snapshot data", async () => {
    const expected = byTheDocumentedRule();
    const data = await load();
    expect(data.how).toBe("default");
    expect(data.params.airport).toBe("ATL");
    expect(data.flightId).toBe(expected.flight_id);
  });

  it("is a Delta ATL departure held by the ground stop, on an aircraft with a multi-leg day", async () => {
    const data = await load();
    const f = atl.departures.find((d) => d.flight_id === data.flightId)!;
    expect(f.origin).toBe("ATL");
    expect(f.airline).toBe("DL");
    expect(f.simulated!.outage!.components.outage_hold!.value!).toBeGreaterThan(0);
    expect(ms(f.sched_dep_utc)).toBeGreaterThanOrEqual(ms(WINDOW.start));
    expect(ms(f.sched_dep_utc)).toBeLessThan(ms(WINDOW.end));
    const chain = data.tail?.kind === "ok" ? data.tail.data.chain : [];
    expect(chain.length).toBeGreaterThanOrEqual(DEFAULT_RULE.minLegs);
    expect(chain.every((l) => l.airline === "DL")).toBe(true);
    // recorded choice: if the snapshot is rebuilt and this changes, the change is visible in review
    expect(data.flightId).toBe("20230111-DL0392-ATLDCA");
    expect(f.tail).toBe("N361NW");
  });

  it("is chosen the same way on every load", async () => {
    expect((await load()).flightId).toBe((await load()).flightId);
  });

  describe("the rule on constructed departures", () => {
    const w: Window = { start: "2023-01-11T12:15:00Z", end: "2023-01-11T14:07:00Z" };
    const sim = (hold: number, fixed = false): Simulated => ({
      sim_start_utc: "2023-01-11T14:07:00Z", sim_end_utc: "2023-01-11T16:00:00Z", fixed_at_observed: fixed,
      departure_delay: { value: hold, label: "modelled", unit: "minutes" },
      components: Object.fromEntries(["pre_t0_backlog", "rotation_wait", "outage_hold", "capacity_queue"].map((k) => [k, { value: k === "outage_hold" ? hold : 0, label: "attributed_model", unit: "minutes" }])),
      chain_status: "from_simulated", availability_basis: "x", chain_break_reasons: [],
    }); // fmt: skip
    const flight = (id: string, o: Partial<Flight> & { hold?: number; fixed?: boolean } = {}): Flight => ({
      flight_id: id, airline: "DL", flight_number: id.slice(-4), tail: `N${id.slice(-3)}`, origin: "ATL", dest: "DCA",
      sched_dep_utc: "2023-01-11T12:30:00Z", sched_arr_utc: "2023-01-11T14:30:00Z", actual_dep_utc: "2023-01-11T14:10:00Z", actual_arr_utc: "2023-01-11T16:00:00Z",
      observed_departure_delay: { value: 100, label: "observed", unit: "minutes" }, fate: "simulated", position_status: null, position_airport: null,
      availability_basis: null, position_unknown: false, break_reasons: [],
      simulated: { no_outage: sim(0, o.fixed), outage: sim(o.hold ?? 100, o.fixed) }, ...o,
    }); // fmt: skip
    const chainOf = (...flights: Flight[]): TailDetail => ({ incident_id: "x", tail: "N", runs: { outage: "a", no_outage: "b" }, chain: flights, links: [], note: "" });

    it("admits only simulated, held flights that are scheduled inside the window and not fixed at the observed departure", () => {
      expect(isCandidate(flight("A001"), w)).toBe(true);
      expect(isCandidate(flight("A002", { fate: "cancelled" }), w)).toBe(false);
      expect(isCandidate(flight("A003", { tail: null }), w)).toBe(false);
      expect(isCandidate(flight("A004", { actual_dep_utc: null }), w)).toBe(false);
      expect(isCandidate(flight("A005", { hold: 0 }), w)).toBe(false);
      expect(isCandidate(flight("A006", { fixed: true }), w)).toBe(false);
      expect(isCandidate(flight("A007", { sched_dep_utc: "2023-01-11T12:14:00Z" }), w)).toBe(false);
      expect(isCandidate(flight("A008", { sched_dep_utc: w.end }), w)).toBe(false); // the window is half-open
      expect(isCandidate(flight("A009", { sched_dep_utc: w.start }), w)).toBe(true);
    });

    it("ranks Delta first, then the earlier scheduled departure, then the flight id", () => {
      const ranked = rankCandidates(
        [
          flight("B001", { airline: "AA", sched_dep_utc: "2023-01-11T12:20:00Z" }),
          flight("B003", { sched_dep_utc: "2023-01-11T13:00:00Z" }),
          flight("B002", { sched_dep_utc: "2023-01-11T13:00:00Z" }),
          flight("B004", { sched_dep_utc: "2023-01-11T12:40:00Z" }),
        ],
        w,
      );
      expect(ranked.map((f) => f.flight_id)).toEqual(["B004", "B002", "B003", "B001"]);
    });

    it("needs a rotation of at least the minimum legs with no removed leg, and only Delta legs for a Delta flight", () => {
      const f = flight("C001");
      const leg = (id: string, o: Partial<Flight> = {}) => flight(id, o);
      const four = [f, leg("C002"), leg("C003"), leg("C004")];
      expect(hasRotation(f, chainOf(...four))).toBe(true);
      expect(hasRotation(f, chainOf(f, leg("C002"), leg("C003")))).toBe(false); // too short
      expect(hasRotation(f, chainOf(...four.slice(1)))).toBe(false); // the flight is not in its own chain
      expect(hasRotation(f, chainOf(f, leg("C002"), leg("C003"), leg("C004", { fate: "cancelled" })))).toBe(false);
      expect(hasRotation(f, chainOf(f, leg("C002"), leg("C003"), leg("C004", { airline: "OO" })))).toBe(false);
      const other = flight("C005", { airline: "AA" });
      expect(hasRotation(other, chainOf(other, leg("C002"), leg("C003"), leg("C004")))).toBe(true); // the Delta-only test is for Delta flights
    });

    it("skips a Delta flight whose aircraft has a short day, and falls back to another airline only when no Delta flight qualifies", async () => {
      const short = flight("D001", { sched_dep_utc: "2023-01-11T12:15:00Z" });
      const longer = flight("D002", { sched_dep_utc: "2023-01-11T12:30:00Z" });
      const aa = flight("D003", { airline: "AA", sched_dep_utc: "2023-01-11T12:15:00Z" });
      const chains = new Map<string, TailDetail>([
        [short.tail!, chainOf(short)],
        [longer.tail!, chainOf(longer, flight("E001"), flight("E002"), flight("E003"))],
        [aa.tail!, chainOf(aa, flight("E004", { airline: "AA" }), flight("E005", { airline: "AA" }), flight("E006", { airline: "AA" }))],
      ]);
      const loadTail = async (t: string): Promise<ApiResult<TailDetail>> => ({ kind: "ok", data: chains.get(t)! });
      expect((await chooseDefault([short, longer, aa], w, loadTail))!.flight.flight_id).toBe("D002");
      expect((await chooseDefault([short, aa], w, loadTail))!.flight.flight_id).toBe("D003");
      expect(await chooseDefault([short], w, loadTail)).toBeNull();
    });
  });
});

// --- the delay components -----------------------------------------------------------------------------------------

describe("the delay components", () => {
  it("add up to the simulated delay in both runs of the default flight", async () => {
    const data = await load();
    const f = atl.departures.find((d) => d.flight_id === data.flightId)!;
    for (const run of ["no_outage", "outage"] as const) {
      const r = runOf(run, f.simulated![run])!;
      expect(r.fixed).toBe(false);
      expect(r.parts.map((p) => p.key)).toEqual(["pre_t0_backlog", "rotation_wait", "outage_hold", "capacity_queue"]);
      expect(r.parts.every((p) => p.value.label === "attributed_model")).toBe(true);
      expect(r.parts.reduce((s, p) => s + p.value.value!, 0)).toBeCloseTo(r.total.value!, 9);
      expect(r.sumMatches).toBe(true);
      expect(r.total.label).toBe("modelled");
    }
  });

  it("add up for every simulated ATL departure whose start the model computes", () => {
    let checked = 0;
    for (const f of atl.departures) {
      for (const run of ["no_outage", "outage"] as const) {
        const sim = f.simulated?.[run];
        if (!sim || sim.fixed_at_observed) continue;
        expect(runOf(run, sim)!.sumMatches, `${f.flight_id} ${run}`).toBe(true);
        checked++;
      }
    }
    expect(checked).toBeGreaterThan(1000);
  });

  it("are drawn as segments whose values add up to the total, on one scale for both runs", async () => {
    render(<TraceView data={await load()} />);
    const bars = within(screen.getByTestId("stacked-bars"));
    const rows = bars.getAllByText(/ground stop run/i).map((el) => el.closest("[data-run]")).filter((el): el is Element => el !== null);
    expect(rows.map((r) => r.getAttribute("data-run"))).toEqual(["no_outage", "outage"]);
    const totals = rows.map((row) => {
      const segs = [...row.querySelectorAll<HTMLElement>("[data-component]")];
      expect(segs.map((s) => s.dataset.component)).toEqual(["pre_t0_backlog", "rotation_wait", "outage_hold", "capacity_queue"]);
      return { sum: segs.reduce((s, e) => s + Number(e.dataset.value), 0), width: segs.reduce((s, e) => s + parseFloat(e.style.width), 0) };
    });
    const table = screen.getByRole("table", { name: /four delay components/i });
    for (const [i, run] of ["no_outage", "outage"].entries()) {
      const total = Number(table.querySelector('[data-row="total"] td:nth-of-type(' + (i + 1) + ") .labelled-value")!.textContent!.replace("\u2212", "-"));
      expect(totals[i]!.sum, run).toBeCloseTo(total, 6);
      expect(table.querySelector(`[data-row="sum"] td:nth-of-type(${i + 1})`)).toHaveAttribute("data-sum", "matches");
    }
    // the wider run fills its bar, the other is drawn on the same scale
    expect(Math.max(...totals.map((t) => t.width))).toBeCloseTo(100, 6);
    expect(totals[1]!.width).toBeGreaterThan(totals[0]!.width);
  });

  it("show a flight fixed at its observed departure without components", () => {
    const f = atl.departures.find((d) => d.simulated?.outage?.fixed_at_observed && d.simulated.outage.departure_delay.value! > 0)!;
    const r = runOf("outage", f.simulated!.outage)!;
    expect(r.fixed).toBe(true);
    expect(r.sum.value).toBe(0); // no components are stored for it
    expect(r.sumMatches).toBe(false); // so the page names it instead of drawing a bar
  });
});

// --- the page -----------------------------------------------------------------------------------------------------

describe("the five steps", () => {
  it("run top to bottom: the evidence, the schedule, the aircraft's day, what the model says, what actually happened", async () => {
    render(<TraceView data={await load()} />);
    const steps = [...document.querySelectorAll<HTMLElement>("ol.trace-steps > li")];
    expect(steps.map((s) => s.querySelector("h2")!.textContent)).toEqual(["The evidence", "The schedule", "The aircraft's day", "What the model says", "What actually happened"]);
    // each step links to the next
    for (const [i, s] of steps.slice(0, -1).entries()) expect(within(s).getByRole("link", { name: /^Next:/ })).toHaveAttribute("href", `#${steps[i + 1]!.id}`);
    expect(within(steps.at(-1)!).queryByRole("link", { name: /^Next:/ })).toBeNull();
  });

  it("states the evidence: the order and lift claims, the conflict, the assumed window, and links to /evidence", async () => {
    render(<TraceView data={await load()} />);
    const step = document.getElementById("step-evidence")!;
    for (const id of ["C01", "C05", "C02", "C04"]) expect(within(step).getAllByRole("link", { name: id })[0]).toHaveAttribute("href", `/evidence#claim-${id}`);
    expect(step.querySelector('[data-boundary="start"]')!.querySelectorAll("li > blockquote[data-claim]")).toHaveLength(2); // C01 and C05 behind the two start readings
    expect(step.querySelector('[data-boundary="start"]')!.querySelectorAll("[data-supporting]")).toHaveLength(2); // and each shown as support for the other
    expect(step.querySelector('[data-conflict="end"]')).toHaveTextContent("The sources disagree on the end: 13:50Z vs 14:07Z (C02, C04). The model uses 14:07Z.");
    expect(step).toHaveTextContent("I lifted the ground stop at 9:07 a.m. EST on January 11, 2023");
    expect(step.querySelector(".tag")).toHaveTextContent("assumed");
    expect(within(step).getByRole("link", { name: "See every claim and source" })).toHaveAttribute("href", "/evidence");
    expect(step.querySelector('[data-boundary="end"] .trace-reading-selected [data-claim]')).toHaveAttribute("data-claim", "C02");
  });

  it("shows the schedule of the traced flight", async () => {
    const data = await load();
    const f = atl.departures.find((d) => d.flight_id === data.flightId)!;
    render(<TraceView data={data} />);
    const schedule = within(screen.getByTestId("schedule"));
    expect(schedule.getByText(`${f.airline}${f.flight_number}`)).toBeInTheDocument();
    expect(screen.getByTestId("schedule")).toHaveTextContent("ATL \u2192 DCA");
    expect(screen.getByTestId("schedule").querySelector("dd time")).toHaveAttribute("datetime", f.sched_dep_utc);
    expect(schedule.getByRole("link", { name: f.tail! })).toHaveAttribute("href", `/network?airport=ATL&tail=${f.tail}#details`);
  });

  it("draws the rotation: four lanes, every leg, this flight outlined, the ground-stop band shaded in each lane", async () => {
    const data = await load();
    const tail = data.tail?.kind === "ok" ? data.tail.data : null;
    render(<TraceView data={data} />);
    const timeline = document.querySelector(".trace-timeline")!;
    expect([...timeline.querySelectorAll("[data-lane]")].map((l) => l.getAttribute("data-lane"))).toEqual(["scheduled", "observed", "sim_no_outage", "sim_outage", "carry"]);
    for (const lane of timeline.querySelectorAll("[data-lane]:not([data-lane=carry])")) {
      expect(lane.querySelectorAll("[data-band='ground-stop']")).toHaveLength(1);
      expect(lane.querySelectorAll("[data-flight]")).toHaveLength(tail!.chain.length);
      expect(lane.querySelectorAll("[data-this='true']")).toHaveLength(1);
      expect(lane.querySelector("[data-this='true']")).toHaveAttribute("data-flight", data.flightId!);
    }
    // the band sits where the window sits on the axis
    const legs = legsOf(tail!, data.flightId!);
    const axis = axisOf(legs, WINDOW);
    const band = timeline.querySelector<HTMLElement>("[data-band='ground-stop']")!;
    expect(parseFloat(band.style.left)).toBeCloseTo(pct(axis, WINDOW.start), 6);
    expect(parseFloat(band.style.left) + parseFloat(band.style.width)).toBeCloseTo(pct(axis, WINDOW.end), 6);
    // every drawn time is on the axis
    for (const l of legs) for (const s of [l.scheduled, l.observed, l.simulated.no_outage, l.simulated.outage]) if (s) expect(ms(s.start) >= axis.t0 && ms(s.end) <= axis.t1).toBe(true);
  });

  it("compares the observed delay with the model's, and labels the difference residual", async () => {
    const data = await load();
    const f = atl.departures.find((d) => d.flight_id === data.flightId)!;
    render(<TraceView data={data} />);
    const row = document.querySelector('#step-actual [data-row="delay"]')!;
    const chips = [...row.querySelectorAll(".labelled")].map((l) => l.getAttribute("data-label"));
    expect(chips).toEqual(["observed", "modelled", "residual"]);
    const diff = residualOf(f.observed_departure_delay, f.simulated!.outage!.departure_delay);
    expect(diff).toEqual({ value: f.observed_departure_delay.value! - f.simulated!.outage!.departure_delay.value!, label: "residual", unit: "minutes" });
    expect(row.querySelectorAll("td")[2]!.querySelector(".labelled-value")!.textContent!.replace("\u2212", "-")).toBe(String(diff.value));
    expect(residualOf({ value: null, label: "observed" }, null).value).toBeNull();
  });

  it("shows the BTS delay-cause minutes of the traced flight and the next leg, equal to their BTS rows", async () => {
    // The two rows of DL392 in data/normalized/2023-01-11.parquet (read with pandas): ATL to DCA, then DCA to ATL on the same tail.
    // BTS fills the cause minutes of a flight that arrives 15 or more minutes late; the five add up to its arrival delay.
    const BTS_ROWS = {
      "20230111-DL0392-ATLDCA": { CarrierDelay: 135, WeatherDelay: 0, NASDelay: 0, SecurityDelay: 0, LateAircraftDelay: 0, ArrDelayMinutes: 135 },
      "20230111-DL0392-DCAATL": { CarrierDelay: 0, WeatherDelay: 0, NASDelay: 0, SecurityDelay: 0, LateAircraftDelay: 118, ArrDelayMinutes: 118 },
    } as const;
    const data = await load();
    expect(data.flightId).toBe("20230111-DL0392-ATLDCA");
    render(<TraceView data={data} />);
    const table = within(screen.getByTestId("causes")).getByRole("table", { name: /delay-cause|reported to BTS/i }) as HTMLTableElement;
    expect([...table.tBodies[0]!.rows].map((r) => r.getAttribute("data-cause"))).toEqual(["CarrierDelay", "WeatherDelay", "NASDelay", "SecurityDelay", "LateAircraftDelay"]);
    expect([...table.tBodies[0]!.rows].map((r) => r.cells[0]!.textContent)).toEqual(["Carrier", "Weather", "NAS", "Security", "Late aircraft"]);
    expect([...table.tHead!.rows[0]!.cells].slice(1).map((c) => c.getAttribute("data-flight"))).toEqual(["20230111-DL0392-ATLDCA", "20230111-DL0392-DCAATL"]);
    expect(table.tHead!.rows[0]!.cells[1]).toHaveTextContent("this flight");
    expect(table.tHead!.rows[0]!.cells[2]).toHaveTextContent("next leg");
    const expectedLabel = { CarrierDelay: "not_attributed", WeatherDelay: "not_attributed", SecurityDelay: "not_attributed", NASDelay: "attributed_data", LateAircraftDelay: "attributed_data" } as const;
    for (const [col, [id, row]] of Object.entries(BTS_ROWS).entries()) {
      for (const tr of table.tBodies[0]!.rows) {
        const key = tr.getAttribute("data-cause") as keyof typeof expectedLabel;
        const shown = tr.cells[col + 1]!;
        // a zero in the BTS row is still a value: it is shown as 0 with its label, not as "not reported"
        expect(shown.querySelector(".labelled-value")?.textContent, `${id} ${key}`).toBe(String(row[key]));
        expect(shown.querySelector(".labelled")?.getAttribute("data-label"), `${id} ${key}`).toBe(expectedLabel[key]);
        expect(shown.querySelector(".chip")?.getAttribute("data-label"), `${id} ${key}`).toBe(expectedLabel[key]);
      }
    }
    // and the data the page read: the same five values, with the same labels, as the snapshot responses
    const chain = data.tail?.kind === "ok" ? data.tail.data.chain : [];
    for (const [id, row] of Object.entries(BTS_ROWS)) {
      const f = chain.find((l) => l.flight_id === id)!;
      expect(Object.fromEntries(Object.entries(f.delay_causes!).map(([k, v]) => [k, v.value]))).toEqual({
        CarrierDelay: row.CarrierDelay, WeatherDelay: row.WeatherDelay, NASDelay: row.NASDelay, SecurityDelay: row.SecurityDelay, LateAircraftDelay: row.LateAircraftDelay,
      });
      const arrivalDelay = (ms(f.actual_arr_utc!) - ms(f.sched_arr_utc)) / 60_000;
      expect(Object.values(f.delay_causes!).reduce((s, v) => s + (v.value ?? 0), 0)).toBe(row.ArrDelayMinutes);
      expect(arrivalDelay).toBe(row.ArrDelayMinutes);
    }
  });

  it("matches the BTS arrival delay for every ATL departure with cause minutes, and shows a blank BTS field as not reported", async () => {
    let filled = 0;
    for (const f of atl.departures) {
      const values = Object.values(f.delay_causes!);
      expect(values).toHaveLength(5);
      if (values.every((v) => v.value === null)) continue;
      filled++;
      if (!f.actual_arr_utc) continue;
      expect(values.reduce((s, v) => s + (v.value ?? 0), 0), f.flight_id).toBeCloseTo((ms(f.actual_arr_utc) - ms(f.sched_arr_utc)) / 60_000, 6);
    }
    expect(filled).toBeGreaterThan(100);
    const early = atl.departures.find((f) => f.fate === "simulated" && f.tail && Object.values(f.delay_causes!).every((v) => v.value === null))!;
    render(<TraceView data={await load({ airport: "ATL", flight: early.flight_id })} />);
    const column = [...document.querySelectorAll("[data-testid=causes] thead th")].findIndex((th) => th.getAttribute("data-flight") === early.flight_id);
    for (const tr of document.querySelectorAll("[data-testid=causes] tbody tr")) expect(tr.querySelectorAll("td")[column - 1]).toHaveTextContent("not reported by BTS");
  });

  it("states the cause line word for word for the default flight, under the cause table", async () => {
    render(<TraceView data={await load()} />);
    expect(screen.getByTestId("cause-line").textContent).toBe(
      "Cause codes are reported by the airline and are not causal proof. This flight was scheduled inside the ground-stop window, yet its delay is recorded under Carrier; a ground stop can appear under Carrier, Weather or NAS. Late aircraft on the next leg is the delay carried forward through the aircraft's rotation.",
    );
    expect(screen.getByTestId("causes").lastElementChild!.previousElementSibling).toBe(screen.getByTestId("cause-line"));
    expect(document.getElementById("step-actual")!.contains(screen.getByTestId("causes"))).toBe(true);
  });

  describe("the cause line follows the traced flight's data", () => {
    const inside = (f: Flight) => ms(f.sched_dep_utc) >= ms(WINDOW.start) && ms(f.sched_dep_utc) < ms(WINDOW.end);
    const largest = (f: Flight) => {
      // the cause with the most minutes, written out again from the data (ties: the earlier of the five)
      let best: [string, number] | null = null;
      for (const k of ["CarrierDelay", "WeatherDelay", "NASDelay", "SecurityDelay", "LateAircraftDelay"]) {
        const v = f.delay_causes![k]!.value ?? 0;
        if (v > (best?.[1] ?? 0)) best = [k, v];
      }
      return best?.[0] ?? null;
    };
    const named = { CarrierDelay: "Carrier", WeatherDelay: "Weather", NASDelay: "NAS", SecurityDelay: "Security", LateAircraftDelay: "Late aircraft" } as const;
    const traceable = atl.departures.filter((f) => f.fate === "simulated" && f.tail);
    const pick = (cause: string | null, isInside: boolean) => traceable.find((f) => largest(f) === cause && inside(f) === isInside)!;

    async function lineFor(f: Flight): Promise<string> {
      const view = render(<TraceView data={await load({ airport: "ATL", flight: f.flight_id })} />);
      const line = within(view.container).getByTestId("cause-line").textContent!;
      view.unmount();
      return line;
    }

    it.each([
      ["CarrierDelay", true, "This flight was scheduled inside the ground-stop window, yet its delay is recorded under Carrier; "],
      ["NASDelay", true, "This flight was scheduled inside the ground-stop window, and its delay is recorded under NAS; "],
      ["WeatherDelay", true, "This flight was scheduled inside the ground-stop window, and its delay is recorded under Weather; "],
      ["SecurityDelay", true, "This flight was scheduled inside the ground-stop window, yet its delay is recorded under Security; "],
      ["LateAircraftDelay", true, "This flight was scheduled inside the ground-stop window, yet its delay is recorded under Late aircraft; "],
      ["CarrierDelay", false, "This flight's delay is recorded under Carrier; "],
      ["LateAircraftDelay", false, "This flight's delay is recorded under Late aircraft; "],
    ] as const)("names the largest cause, %s, for a flight scheduled inside the window: %s", async (cause, isInside, clause) => {
      const f = pick(cause, isInside);
      expect(f, `a ${cause} flight, inside the window: ${isInside}`).toBeDefined();
      expect(named[cause]).toBeDefined();
      expect(await lineFor(f)).toBe(`Cause codes are reported by the airline and are not causal proof. ${clause}a ground stop can appear under Carrier, Weather or NAS. Late aircraft on the next leg is the delay carried forward through the aircraft's rotation.`);
    });

    it("leaves the clause about the flight out when it has no cause minutes", async () => {
      for (const isInside of [true, false]) {
        const f = pick(null, isInside);
        expect(f).toBeDefined();
        const line = await lineFor(f);
        expect(line).toBe("Cause codes are reported by the airline and are not causal proof. A ground stop can appear under Carrier, Weather or NAS. Late aircraft on the next leg is the delay carried forward through the aircraft's rotation.");
        expect(line).not.toContain("recorded under");
      }
    });

    it("treats a flight whose five fields are all 0 as having no cause minutes, and a response without delay_causes the same", () => {
      const f = pick("CarrierDelay", true);
      const zeros: Flight = { ...f, delay_causes: Object.fromEntries(Object.entries(f.delay_causes!).map(([k, v]) => [k, { ...v, value: 0 }])) };
      expect(leadingCause(zeros)).toBeNull();
      expect(causeLine(zeros, WINDOW)).not.toContain("recorded under");
      const bare: Flight = { ...atl.departures[0]! };
      delete bare.delay_causes;
      expect(leadingCause(bare)).toBeNull();
      expect(causeLine(bare, WINDOW)).not.toContain("recorded under");
    });

    it("picks the first of two equal causes, and the window is half-open", () => {
      const f = pick("CarrierDelay", true);
      const tied: Flight = { ...f, delay_causes: { ...f.delay_causes!, CarrierDelay: { ...f.delay_causes!.CarrierDelay!, value: 30 }, NASDelay: { ...f.delay_causes!.NASDelay!, value: 30 } } };
      expect(leadingCause(tied)!.key).toBe("CarrierDelay");
      expect(scheduledInside({ ...f, sched_dep_utc: WINDOW.start }, WINDOW)).toBe(true);
      expect(scheduledInside({ ...f, sched_dep_utc: WINDOW.end }, WINDOW)).toBe(false);
      expect(scheduledInside(f, null)).toBe(false);
    });
  });
  it("marks the next leg in the rotation timeline and flags its observed delay", async () => {
    const data = await load();
    const tail = data.tail?.kind === "ok" ? data.tail.data : null;
    const legs = legsOf(tail!, data.flightId!);
    const next = legs.find((l) => l.isNext)!;
    expect(legs.filter((l) => l.isNext)).toHaveLength(1);
    expect(legs.indexOf(next)).toBe(legs.findIndex((l) => l.isThis) + 1);
    expect(next.flight.flight_id).toBe("20230111-DL0392-DCAATL");
    render(<TraceView data={data} />);
    const timeline = document.querySelector(".trace-timeline")!;
    const marked = timeline.querySelectorAll("[data-next='true']");
    expect([...marked].every((m) => m.getAttribute("data-flight") === next.flight.flight_id)).toBe(true);
    expect(timeline.querySelector("[data-lane=observed] .trace-leg-next")).toHaveAttribute("data-flight", next.flight.flight_id);
    expect(timeline.querySelectorAll(".trace-leg-next")).toHaveLength(1); // only the observed lane
    const flag = timeline.querySelector("[data-flag=next-leg-delay]")!;
    expect(flag.querySelector(".labelled")).toHaveAttribute("data-label", "observed");
    expect(flag.querySelector(".labelled-value")!.textContent).toBe(String(next.observedDelay.value));
    expect(flag.querySelector(".chip")).toHaveAttribute("data-label", "observed");
    // the text alternative names the leg too
    expect(document.querySelector(".trace-rotation tr[data-next=true]")).toHaveTextContent("next leg");
    expect(timeline.getAttribute("aria-label")).toContain("The next leg is outlined with a dashed line");
  });

  it("shows the Evidence page's supporting claims under each reading, from the same supportingClaims function", async () => {
    const claims = snapshotJson<Claim[]>(`${INCIDENT_PATH}/claims`);
    render(<TraceView data={await load()} />);
    const step = document.getElementById("step-evidence")!;
    const rendered = (boundary: string, candidate: string) =>
      [...step.querySelectorAll(`[data-boundary="${boundary}"] li[data-candidate="${candidate}"] [data-field="supporting"] [data-claim]`)].map((e) => e.getAttribute("data-claim"));
    for (const c of incident.ground_stop.candidates) {
      for (const boundary of ["start", "end"] as const) {
        const reading = c[boundary]!;
        const expected = supportingClaims(c.source_id, reading, claims, boundary).map((x) => x.id);
        expect(rendered(boundary, c.label), `${c.label} ${boundary}`).toEqual(expected);
      }
    }
    // the values themselves: the AOPA notice (P-0009) under the S1 end reading, the other source's order statement under each start
    expect(rendered("end", "S1 Nolen testimony")).toEqual(["C15"]);
    expect(rendered("end", "S2 FAA statements")).toEqual([]);
    expect(rendered("start", "S1 Nolen testimony")).toEqual(["C05"]);
    expect(rendered("start", "S2 FAA statements")).toEqual(["C01"]);
    const c15 = step.querySelector('[data-boundary="end"] [data-field="supporting"] [data-claim="C15"]')!;
    expect(within(c15 as HTMLElement).getByRole("link", { name: "C15" })).toHaveAttribute("href", "/evidence#claim-C15");
    expect(c15).toHaveTextContent("The agency posted notice at 9:07 a.m. that the ground stop had been lifted.");
    expect(c15).toHaveTextContent("It is the time of a notice, not stated as the time of the lift.");
    expect(step.querySelector('[data-boundary="end"] [data-field="supporting"]')).toHaveTextContent("Supporting claims, other sources");
    // support is shown apart from the claims behind a reading, and changes nothing about the window or the conflict
    expect([...step.querySelectorAll('[data-boundary="end"] li[data-candidate="S1 Nolen testimony"] > blockquote[data-claim]')].map((e) => e.getAttribute("data-claim"))).toEqual(["C02"]);
    expect(step.querySelector(".trace-reading-selected [data-candidate]")).toBeNull();
    expect(step.querySelector('[data-conflict="end"]')).toHaveTextContent("The sources disagree on the end: 13:50Z vs 14:07Z (C02, C04). The model uses 14:07Z.");
    expect(step.querySelector('[data-boundary="end"] .trace-reading-selected')).toHaveAttribute("data-candidate", "S1 Nolen testimony");
    expect(unlabelledValues(document.body)).toEqual([]);
    expect(bareNumbers(document.querySelector(".trace")!)).toEqual([]);
  });
  it("ends with the closing line", async () => {
    render(<TraceView data={await load()} />);
    expect(screen.getByTestId("closing")).toHaveTextContent(
      "Every step above comes from a different source: official statements, the BTS schedule, aircraft rotations, the simulation, and BTS actuals. EVENTWEFT stitches them into one story.",
    );
    const last = document.querySelector(".trace")!.lastElementChild!;
    expect(last).toBe(screen.getByTestId("closing"));
  });
});

describe("the picker", () => {
  it("offers every airport, then the departures of the airport shown, the same list as the drill-down", async () => {
    const data = await load();
    render(<TraceView data={data} />);
    const picker = within(screen.getByTestId("trace-picker"));
    const airports = [...(picker.getByRole("combobox", { name: "Airport" }) as HTMLSelectElement).options].map((o) => o.value);
    expect(airports).toHaveLength(326);
    expect(airports).toEqual([...airports].sort());
    const departures = picker.getByRole("combobox", { name: "Departure from ATL" }) as HTMLSelectElement;
    const flights = [...departures.options].map((o) => o.value).filter(Boolean);
    expect(flights.sort()).toEqual(atl.departures.map((d) => d.flight_id).sort());
    expect(departures.value).toBe(data.flightId);
    expect(picker.getByRole("button", { name: "Show departures" }).closest("form")).toHaveAttribute("action", "/trace");
  });

  it("traces the flight named in the URL, and says so when it is not there", async () => {
    const picked = await load({ airport: "ATL", flight: "20230111-9E4631-ATLFAY" });
    expect(picked.how).toBe("picked");
    expect(picked.flightId).toBe("20230111-9E4631-ATLFAY");
    expect((await load({ flight: "20230111-9E4631-ATLFAY" })).params.airport).toBe("ATL"); // the origin is read from the id
    const unknown = await load({ airport: "ATL", flight: "20230111-XX0000-ATLFAY" });
    expect(unknown.how).toBe("unknown");
    render(<TraceView data={unknown} />);
    expect(screen.getByRole("status")).toHaveTextContent("No departure 20230111-XX0000-ATLFAY from ATL in this data.");
    expect(document.querySelector("ol.trace-steps")).toBeNull();
  });

  it("shows only the picker for another airport until a departure is chosen", async () => {
    const data = await load({ airport: "AUS" });
    expect(data.how).toBe("none");
    render(<TraceView data={data} />);
    expect(screen.getByRole("status")).toHaveTextContent("Choose a departure from this airport to trace it.");
    expect(document.querySelector("ol.trace-steps")).toBeNull();
    expect(screen.getByRole("button", { name: "Trace this flight" })).toBeInTheDocument();
  });

  it("traces a flight that is not in the runs without inventing a simulation", async () => {
    const cancelled = atl.departures.find((d) => d.fate === "cancelled")!;
    render(<TraceView data={await load({ airport: "ATL", flight: cancelled.flight_id })} />);
    expect(document.getElementById("step-model")).toHaveTextContent(`This flight is not in the runs (fate: cancelled)`);
    expect(document.querySelector("#step-actual [data-row='delay']")).toHaveTextContent("not simulated");
    expect(unlabelledValues(document.body)).toEqual([]);
  });

  it("reads the parameters strictly", () => {
    expect(parseTraceParams({})).toEqual({ airport: "ATL", flight: null });
    expect(parseTraceParams({ airport: "aus" })).toEqual({ airport: "AUS", flight: null });
    expect(parseTraceParams({ airport: "../../x", flight: "<script>" })).toEqual({ airport: "ATL", flight: null });
    expect(parseTraceParams({ flight: "20230111-DL0392-ATLDCA" })).toEqual({ airport: "ATL", flight: "20230111-DL0392-ATLDCA" });
  });
});

// --- labels, wording, overflow ------------------------------------------------------------------------------------

/** The text of an element with a space between text nodes, so that adjacent cells do not run together. */
function spacedText(root: Element): string {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const parts: string[] = [];
  for (let n = walker.nextNode(); n; n = walker.nextNode()) parts.push(n.textContent ?? "");
  return parts.join(" ");
}

/** The text nodes with digits that are not a labelled value, a time, or a name (flight and tail ids, claim ids, quoted excerpts). */
function bareNumbers(root: Element): string[] {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const bare: string[] = [];
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const el = n.parentElement!;
    const text = (n.textContent ?? "").replace(/\bT0\b|\bS\d\b|\bpre_t0_backlog\b/g, ""); // names: the model's start time, a source, a component key
    if (!/\d/.test(text)) continue;
    if (el.closest(".labelled, time, .ident, .quote, option, code, cite")) continue;
    if (el.closest("a") && /^C\d+$/.test(text.trim())) continue; // claim ids are names, not numbers
    bare.push(text.trim());
  }
  return bare;
}

describe("labels", () => {
  it("give every number its chip: on itself, or on its column", async () => {
    render(<TraceView data={await load()} />);
    const page = document.querySelector(".trace")!;
    expect(unlabelledValues(page)).toEqual([]);
    expect(bareNumbers(page)).toEqual([]);
    const labels = new Set([...page.querySelectorAll<HTMLElement>(".labelled")].map((e) => e.getAttribute("data-label")));
    expect(labels).toEqual(new Set(["observed", "modelled", "attributed_model", "residual", "not_attributed", "attributed_data"]));
    for (const l of page.querySelectorAll(".labelled")) expect(["observed", "modelled", "attributed_model", "residual", "not_attributed", "attributed_data"]).toContain(l.getAttribute("data-label"));
  });

  it("keep the model's components attributed (model) and the simulated delay modelled", async () => {
    render(<TraceView data={await load()} />);
    const table = screen.getByRole("table", { name: /four delay components/i }) as HTMLTableElement;
    const header = [...table.tHead!.rows[0]!.cells].slice(1);
    for (const h of header) expect(h.querySelector("[data-column-label]")).toHaveAttribute("data-column-label", "attributed_model");
    for (const cell of table.querySelectorAll('[data-row="total"] .labelled')) expect(cell).toHaveAttribute("data-label", "modelled");
    for (const cell of table.querySelectorAll('[data-row="total"] .chip')) expect(cell).toHaveAttribute("data-label", "modelled");
    for (const cell of table.querySelectorAll("[data-component] .labelled")) expect(cell).toHaveAttribute("data-label", "attributed_model");
  });
});

describe("wording", () => {
  it("uses no causal words, and says modelled, observed and attributed", async () => {
    render(<TraceView data={await load()} />);
    const page = document.querySelector(".trace")!;
    const text = [spacedText(page), ...[...page.querySelectorAll("[aria-label], [title]")].map((e) => `${e.getAttribute("aria-label") ?? ""} ${e.getAttribute("title") ?? ""}`)].join(" ");
    // The disclaimer under the cause table is the one place that says "causal", and BTS call their categories "causes": both are named exactly.
    const line = screen.getByTestId("cause-line").textContent!;
    const allowed = text.replace(line, "").replace(/\bdelay[- ]causes?\b|\bCause\b|\bcauses\b/gi, "");
    expect(text).toContain(line);
    expect(allowed.match(CAUSAL)?.[0] ?? null).toBeNull();
    expect(text).not.toMatch(/\bunexplained\b/i); // R is what the model does not reproduce
    expect(text).not.toMatch(/\bcapacity\b(?!_queue)/i); // the departure rates are a throughput proxy
    expect(text).toMatch(/modelled/);
    expect(text).toMatch(/observed/i);
    expect(text).toMatch(/attributed/);
  });

  it("uses no causal words in the default-flight rule", async () => {
    render(<TraceView data={await load()} />);
    expect(document.querySelector("[data-how='default']")!.textContent).not.toMatch(CAUSAL);
  });
});

describe("no horizontal overflow at 360, 1024 and 1920 px", () => {
  const css = readFileSync(join(__dirname, "..", "app", "globals.css"), "utf-8");
  const rules = [...css.matchAll(/([^{}]+)\{([^}]*)\}/g)].filter(([, sel]) => /\.trace|\.quote|\.ident/.test(sel!));

  it("keeps every table and the timeline in a scrolling wrapper", async () => {
    render(<TraceView data={await load()} />);
    const page = document.querySelector(".trace")!;
    const tables = [...page.querySelectorAll("table")];
    expect(tables.length).toBeGreaterThanOrEqual(3);
    for (const t of tables) expect(t.closest(".table-scroll, .canvas-wrap"), t.className).not.toBeNull();
    const timeline = page.querySelector<HTMLElement>(".trace-timeline")!;
    expect(timeline.closest(".canvas-wrap")).not.toBeNull();
    expect(timeline.getAttribute("style") ?? "").toBe(""); // its minimum width is in the stylesheet, next to .canvas-wrap's overflow-x
    expect(css).toMatch(/\.canvas-wrap\s*\{[^}]*overflow-x:\s*auto/);
    expect(css).toMatch(/\.table-scroll\s*\{[^}]*overflow-x:\s*auto/);
  });

  it("sets no fixed width on the page except the timeline's minimum inside its scroller, and lets ids and quotes wrap", () => {
    expect(rules.length).toBeGreaterThan(20);
    for (const [, sel, body] of rules) {
      for (const m of body!.matchAll(/(?:^|[\s;])(min-)?width:\s*(\d+(?:\.\d+)?)(px|rem|em)/g)) {
        const px = Number(m[2]) * (m[3] === "px" ? 1 : 16);
        if (sel!.trim() === ".trace-timeline") continue; // checked below
        expect(px, `${sel!.trim()}: ${m[0].trim()}`).toBeLessThanOrEqual(32);
      }
    }
    expect(css).not.toMatch(/repeat\(auto-fit,\s*minmax\(\d+px/);
    expect(css).toMatch(/\.trace-timeline\s*\{[^}]*min-width:\s*56rem/);
    expect(css).toMatch(/\.trace-form select\s*\{[^}]*max-width:\s*100%/);
    expect(css).toMatch(/\.trace-reading\s*\{[^}]*overflow-wrap:\s*anywhere/);
    expect(css).toMatch(/\.ident\s*\{[^}]*overflow-wrap:\s*anywhere/);
    expect(css).toMatch(/\.trace-row\s*\{[^}]*grid-template-columns:\s*10rem minmax\(0, 1fr\)/);
  });

  it("makes the step list, the bars and the forms shrink with the screen", () => {
    for (const sel of [".trace-step", ".trace-bar-row", ".trace-form"]) {
      const rule = rules.find(([, s]) => s!.trim() === sel);
      expect(rule, sel).toBeDefined();
    }
    expect(css).toMatch(/\.trace-step\s*\{[^}]*min-width:\s*0/);
    expect(css).toMatch(/\.trace-bar-row\s*\{[^}]*grid-template-columns:\s*minmax\(0, 1fr\)/);
    expect(css).toMatch(/\.trace-form\s*\{[^}]*flex-wrap:\s*wrap/);
  });
});

// --- navigation, snapshot -----------------------------------------------------------------------------------------

describe("navigation", () => {
  beforeEach(() => {
    pathname.value = "/trace";
  });
  it('adds "Trace a flight" to the nav and marks it current on /trace', () => {
    render(<Nav />);
    const link = screen.getByRole("link", { name: "Trace a flight" });
    expect(link).toHaveAttribute("href", "/trace");
    expect(link).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Overview" })).not.toHaveAttribute("aria-current");
    expect(screen.getAllByRole("link").map((a) => a.textContent)).toEqual(["Overview", "Evidence & Timeline", "Dependency Network", "Simulation & Validation", "Trace a flight"]);
  });
});

describe("the page in snapshot mode", () => {
  const fetchSpy = vi.fn(async () => {
    throw new Error("snapshot mode must not call the API");
  });
  beforeEach(() => {
    vi.stubEnv("EVENTWEFT_DATA_MODE", "snapshot");
    vi.stubEnv("EVENTWEFT_SNAPSHOT_DIR", SNAPSHOT);
    vi.stubGlobal("fetch", fetchSpy);
    connection.mockClear();
    fetchSpy.mockClear();
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  async function page(sp: Record<string, string> = {}) {
    const Page = (await import("@/app/trace/page")).default as (props: { searchParams: Promise<Record<string, string>> }) => Promise<ReactElement>;
    render(await Page({ searchParams: Promise.resolve(sp) }));
  }

  it("renders the default flight from the snapshot files alone, with no API call", async () => {
    await page();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Trace a flight");
    expect(document.querySelectorAll("ol.trace-steps > li")).toHaveLength(5);
    expect(document.getElementById("step-schedule")).toHaveTextContent("DL0392");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(document.body).not.toHaveTextContent("Not in the static snapshot");
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(connection).not.toHaveBeenCalled();
    expect(unlabelledValues(document.body)).toEqual([]);
  });

  it("finds everything it reads in the snapshot manifest, so the export needs no extension", async () => {
    const manifest = readManifest(SNAPSHOT);
    const data: TraceData = await load();
    const files = [
      `${INCIDENT_PATH}.json.gz`, `${INCIDENT_PATH}/claims.json.gz`, `${INCIDENT_PATH}/network~level=airport.json.gz`,
      `${INCIDENT_PATH}/network/airport/ATL.json.gz`, `${INCIDENT_PATH}/network/tail/N361NW.json.gz`,
    ]; // fmt: skip
    for (const f of files) expect(manifest.files[f], f).toBeDefined();
    expect(data.tail?.kind).toBe("ok");
  });
});
