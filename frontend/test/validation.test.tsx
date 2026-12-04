/** Simulation & Validation rendered from the recorded API responses (test/fixtures/api). */
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ValidationView } from "@/components/validation/ValidationView";
import type { ApiResult } from "@/lib/api";
import type { ValidationList } from "@/lib/types";
import { labelSize } from "@/lib/network";
import {
  CHART,
  DEFAULTS,
  groundStopLanes,
  hrefWith,
  loadValidationPage,
  parseInline,
  parseMarkdown,
  parseParams,
  seriesOf,
  type Detail,
  type Panels,
  type ValidationParams,
  type VerifyResult,
} from "@/lib/validation";

import { unlabelledValues } from "./label-rules";
import { BASE, fresh, full, recordedFetcher, type Recording } from "./recorded";

// These tests render whole pages and read thousands of snapshot files: on a busy machine they can pass 5 s, vitest's default.
// The longer limit is for this file only; the global timeout is unchanged (vitest.config.mts).
vi.setConfig({ testTimeout: 30_000 });

const LIST = fresh.validation.body as ValidationList;
const BASELINE = fresh.validationDetail.body as Detail;
const S2 = fresh.validationDetailS2.body as Detail;
const base = LIST.records.find((r) => r.variant === "baseline")!;
const NOT_RECOVERED = "not recovered within summary window";

const okVerify = vi.fn(async (): Promise<ApiResult<VerifyResult>> => ({ kind: "ok", data: full.verify.body as VerifyResult }));

function withFull(): Record<string, Recording> {
  return {
    [full.panels.url]: full.panels,
    [full.statesOutage.url]: full.statesOutage,
    [full.statesNoOutage.url]: full.statesNoOutage,
    [full.runOutage.url]: full.runOutage,
    [full.runNoOutage.url]: full.runNoOutage,
  };
}

async function renderPage(change: Partial<ValidationParams> = {}, override: Record<string, Recording | Response> = {}, verify = okVerify) {
  const params = { ...DEFAULTS, ...change };
  const data = await loadValidationPage(params, recordedFetcher(override), BASE);
  render(<ValidationView data={data} params={params} verify={verify} />);
  return data;
}

const section = (id: string) => document.getElementById(id)!;

describe("URL state and helpers", () => {
  it("parses and writes the view state", () => {
    expect(parseParams({})).toEqual(DEFAULTS);
    expect(parseParams({ variant: "rate_p90", metric: "per_departure", flights: "excluded", airport: "den" })).toEqual({
      variant: "rate_p90", metric: "per_departure", flights: "excluded", airport: "DEN",
    }); // fmt: skip
    expect(parseParams({ variant: "<x>", airport: "toolong" })).toEqual(DEFAULTS);
    expect(hrefWith(DEFAULTS)).toBe("/validation");
    expect(hrefWith(DEFAULTS, { variant: "ground_stop_S2" }, "#series")).toBe("/validation?variant=ground_stop_S2#series");
  });

  it("builds the series from the baseline's hourly network, with the control band in excess terms", () => {
    const points = seriesOf(BASELINE, null, DEFAULTS);
    const rows = BASELINE.positions.included.hourly_network;
    expect(points).toHaveLength(rows.length);
    const i = rows.findIndex((r) => r.hour_utc === "2023-01-11T16:00:00Z");
    const g = rows[i]!.total_excess_departure_delay_minutes;
    expect(points[i]!.D).toEqual(g.D);
    expect(points[i]!.M).toEqual(g.M);
    expect(points[i]!.bandLo).toEqual({ value: g.control_min.value! - g.control_mean.value!, label: "observed", unit: "minutes" });
    expect(points[i]!.bandHi.value).toBe(g.control_max.value! - g.control_mean.value!);
    expect(points[i]!.D.value!).toBeGreaterThan(points[i]!.bandHi.value!); // D at 16Z is beyond the control band
    const per = seriesOf(BASELINE, S2, { ...DEFAULTS, metric: "per_departure", flights: "excluded" });
    expect(per[i]!.D).toEqual(rows[i] && BASELINE.positions.excluded.hourly_network[i]!.excess_departure_delay_minutes_per_scheduled_departure.D);
    expect(per[i]!.overlayM).toEqual(S2.positions.excluded.hourly_network[i]!.excess_departure_delay_minutes_per_scheduled_departure.M);
  });

  it("draws the selected ground stop solid, and S2 and the staggered EWR/ATL release as dashed alternatives", () => {
    const lanes = groundStopLanes(LIST.records);
    expect(lanes.map((l) => [l.variant, l.start.slice(11, 16), l.end.slice(11, 16), l.selected])).toEqual([
      ["baseline", "12:15", "14:07", true],
      ["ground_stop_S2", "12:15", "13:50", false],
      ["staggered_ewr_atl", "12:15", "13:15", false],
    ]);
    expect(lanes.map((l) => l.text)).toEqual([
      "Selected ground stop (S1)",
      "Ground stop S2 (FAA statements) (ground_stop_S2)",
      "Staggered release: ATL and EWR released early (staggered_ewr_atl)",
    ]);
  });

  it("parses the limitations Markdown it needs", () => {
    const blocks = parseMarkdown("# T\n\nIntro line\nmore.\n## Data\n- **Bold.** first\n  continued `code`\n- second\n");
    expect(blocks).toEqual([
      { kind: "heading", level: 1, text: "T" },
      { kind: "paragraph", text: "Intro line more." },
      { kind: "heading", level: 2, text: "Data" },
      { kind: "item", text: "**Bold.** first continued `code`" },
      { kind: "item", text: "second" },
    ]);
    expect(parseInline("**Bold.** first `x`")).toEqual([
      { kind: "bold", text: "Bold." }, { kind: "text", text: " first " }, { kind: "code", text: "x" },
    ]); // fmt: skip
  });
});

describe("the hero chart", () => {
  it("draws D, M and the control band, the summary window, the hours before it as outside the model, and the ground stops", async () => {
    await renderPage();
    const chart = section("series").querySelector<SVGSVGElement>("svg.chart-canvas")!;
    for (const s of ["D", "M", "band"]) expect(chart.querySelector(`[data-series="${s}"]`)?.getAttribute("d")).toMatch(/^M/);
    expect(chart.querySelector('[data-series="overlay"]')).toBeNull();
    expect(chart.querySelector('[data-region="summary-window"]')).not.toBeNull();
    expect(chart.querySelector('[data-region="before-window"]')).not.toBeNull();
    const lanes = [...chart.querySelectorAll<SVGRectElement>("rect[data-lane]")];
    expect(lanes.map((l) => [l.getAttribute("data-lane"), l.classList.contains("lane-selected")])).toEqual([
      ["baseline", true], ["ground_stop_S2", false], ["staggered_ewr_atl", false],
    ]); // fmt: skip
    // the window and ground-stop names are in the legend under the chart, not on the canvas
    const legend = section("series").querySelector<HTMLElement>(".chart-legend-windows")!;
    expect(legend.querySelector('[data-legend="summary-window"]')).toHaveTextContent("Summary window: 12:00Z to 2023-01-12 04:00Z");
    expect(legend.querySelector('[data-legend="before-window"]')).toHaveTextContent("Before the summary window: outside the model");
    expect(legend.querySelector('[data-legend="no-data"]')).toHaveTextContent("No hourly row in the record: 00:00Z to 04:00Z, drawn as a gap, not as zero");
    expect([...legend.querySelectorAll("[data-legend-lane]")].map((l) => l.textContent!.trim())).toEqual([
      "Selected ground stop (S1): 12:15Z to 14:07Z",
      "Ground stop S2 (FAA statements) (ground_stop_S2): 12:15Z to 13:50Z",
      "Staggered release: ATL and EWR released early (staggered_ewr_atl): 12:15Z to 13:15Z",
    ]);
    expect(legend).not.toHaveTextContent(/Row \d/);
    // the selected stop is a shaded band, the alternatives dashed outlines with their own dash patterns
    expect(lanes[0]).toHaveClass("lane-selected");
    expect(lanes.slice(1).every((l) => l.classList.contains("lane-alternative"))).toBe(true);
    expect(new Set(lanes.slice(1).map((l) => l.getAttribute("class"))).size).toBe(2);
    expect(chart.querySelectorAll("rect.hover-column")).toHaveLength(BASELINE.positions.included.hourly_network.length);
  });

  it("puts every hour, the windows and the ground stops on one continuous UTC axis", async () => {
    await renderPage();
    const chart = section("series").querySelector<SVGSVGElement>("svg.chart-canvas")!;
    const rows = BASELINE.positions.included.hourly_network;
    // the axis runs from the first recorded hour to the end of the last, whatever hours are missing in between
    const t0 = Date.parse(rows[0]!.hour_utc);
    const t1 = Date.parse(rows.at(-1)!.hour_utc) + 3_600_000;
    expect(Date.parse(chart.getAttribute("data-t0")!)).toBe(t0);
    expect(Date.parse(chart.getAttribute("data-t1")!)).toBe(t1);
    const X = (iso: string) => CHART.left + ((Date.parse(iso) - t0) / (t1 - t0)) * (CHART.W - CHART.left - CHART.right);
    const num = (el: Element | null, a: string) => Number(el!.getAttribute(a));
    const right = (el: Element | null) => num(el, "x") + num(el, "width");

    // the hours of 2023-01-11 00Z to 03Z have no rows; they keep their width and are drawn as a gap
    expect(rows.some((r) => r.hour_utc === "2023-01-11T02:00:00Z")).toBe(false);
    const gap = chart.querySelector('[data-region="no-data"]')!;
    expect(num(gap, "x")).toBeCloseTo(X("2023-01-11T00:00:00Z"), 3);
    expect(right(gap)).toBeCloseTo(X("2023-01-11T04:00:00Z"), 3);

    // ticks at real three-hour intervals, evenly spaced, including the ones inside the gap
    const ticks = [...chart.querySelectorAll("text[data-tick]")];
    const times = ticks.map((t) => Date.parse(t.getAttribute("data-tick")!));
    expect(times.every((t) => t % (3 * 3_600_000) === 0)).toBe(true);
    expect(times.slice(1).map((t, i) => t - times[i]!)).toEqual(Array(times.length - 1).fill(3 * 3_600_000));
    expect(ticks.map((t) => t.getAttribute("data-tick"))).toEqual(expect.arrayContaining(["2023-01-11T00:00:00Z", "2023-01-11T03:00:00Z"]));
    const tickX = (iso: string) => num(chart.querySelector(`text[data-tick="${iso}"]`), "x");
    expect(tickX("2023-01-11T12:00:00Z")).toBeCloseTo(X("2023-01-11T12:00:00Z"), 3);
    expect(tickX("2023-01-12T03:00:00Z")).toBeCloseTo(X("2023-01-12T03:00:00Z"), 3);

    // the summary window, the hatch before it and the ground stops on the same scale
    const window = chart.querySelector('[data-region="summary-window"] rect')!;
    expect(num(window, "x")).toBeCloseTo(X("2023-01-11T12:00:00Z"), 3);
    expect(right(window)).toBeCloseTo(X("2023-01-12T04:00:00Z"), 3);
    const hatch = chart.querySelector('[data-region="before-window"]')!;
    expect(num(hatch, "x")).toBe(CHART.left);
    expect(right(hatch)).toBeCloseTo(X("2023-01-11T12:00:00Z"), 3);
    // the S1 band and the dashed windows: left and right edges on the time scale, top and bottom on the plot area
    const bottom = (el: Element | null) => num(el, "y") + num(el, "height");
    const s1 = chart.querySelector('rect[data-lane="baseline"]')!;
    expect(num(s1, "x")).toBeCloseTo(X("2023-01-11T12:15:00Z"), 3);
    expect(right(s1)).toBeCloseTo(X("2023-01-11T14:07:00Z"), 3);
    for (const [variant, end] of [["ground_stop_S2", "13:50"], ["staggered_ewr_atl", "13:15"]] as const) {
      const lane = chart.querySelector(`rect[data-lane="${variant}"]`);
      expect(num(lane, "x")).toBeCloseTo(X("2023-01-11T12:15:00Z"), 3);
      expect(right(lane)).toBeCloseTo(X(`2023-01-11T${end}:00Z`), 3);
    }
    for (const lane of chart.querySelectorAll("rect[data-lane]")) {
      expect(num(lane, "y")).toBe(num(window, "y"));
      expect(bottom(lane)).toBe(bottom(window));
    }

    // each hourly value sits at the middle of its hour; the D peak (12:00Z) is inside the window, not in the hatch
    const vertices = [...chart.querySelector('[data-series="D"]')!.getAttribute("d")!.matchAll(/[ML]([\d.]+),([\d.]+)/g)].map((m) => ({ x: Number(m[1]), y: Number(m[2]) }));
    expect(vertices).toHaveLength(rows.filter((r) => r.total_excess_departure_delay_minutes.D.value !== null).length);
    const peak = vertices.reduce((a, b) => (b.y < a.y ? b : a));
    const peakRow = rows.reduce((a, b) => (b.total_excess_departure_delay_minutes.D.value! > a.total_excess_departure_delay_minutes.D.value! ? b : a));
    expect(peakRow.hour_utc).toBe("2023-01-11T12:00:00Z");
    expect(peak.x).toBeCloseTo(X("2023-01-11T12:30:00Z"), 0);
    expect(peak.x).toBeGreaterThan(right(hatch));
    expect(peak.x).toBeGreaterThan(num(window, "x"));
    expect(peak.x).toBeLessThan(right(window));
    // no vertex is drawn inside the gap, and the line is broken there
    expect(vertices.filter((v) => v.x > num(gap, "x") && v.x < right(gap))).toEqual([]);
    expect(chart.querySelector('[data-series="D"]')!.getAttribute("d")!.match(/M/g)!.length).toBeGreaterThanOrEqual(2);
  });

  it("has no two text labels in the chart overlapping", async () => {
    for (const change of [{}, { variant: "ground_stop_S2", metric: "per_departure" as const }]) {
      document.body.innerHTML = "";
      await renderPage(change);
      const texts = [...section("series").querySelectorAll<SVGTextElement>("svg.chart-canvas text")];
      expect(texts.length).toBeGreaterThan(10);
      const boxes = texts.map((t) => {
        const font = Number(t.getAttribute("font-size"));
        expect(font).toBeGreaterThanOrEqual(CHART.font);
        const { w, h } = labelSize(t.textContent ?? "", font);
        const x = Number(t.getAttribute("x"));
        const y = Number(t.getAttribute("y"));
        const anchor = t.getAttribute("text-anchor") ?? "start";
        const x0 = anchor === "middle" ? x - w / 2 : anchor === "end" ? x - w : x;
        return { text: t.textContent, x0, x1: x0 + w, y0: y - h * 0.8, y1: y + h * 0.2 };
      });
      const overlaps: string[] = [];
      boxes.forEach((a, i) =>
        boxes.slice(i + 1).forEach((b) => {
          if (a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1) overlaps.push(`${a.text} / ${b.text}`);
        }),
      );
      expect(overlaps).toEqual([]);
      // and everything stays on the canvas
      for (const b of boxes) {
        expect(b.x0).toBeGreaterThanOrEqual(0);
        expect(b.x1).toBeLessThanOrEqual(CHART.W);
        expect(b.y1).toBeLessThanOrEqual(CHART.H);
      }
    }
  });

  it("shows every value of an hour through the label component on hover", async () => {
    await renderPage();
    const column = section("series").querySelector('rect.hover-column[data-hour="2023-01-11T13:00:00Z"]')!;
    fireEvent.mouseEnter(column);
    const card = document.querySelector<HTMLElement>('[data-chart-card="2023-01-11T13:00:00Z"]')!;
    const g = BASELINE.positions.included.hourly_network.find((h) => h.hour_utc === "2023-01-11T13:00:00Z")!.total_excess_departure_delay_minutes;
    const labels = [...card.querySelectorAll(".labelled")].map((l) => l.getAttribute("data-label"));
    expect(labels).toEqual(["attributed_data", "attributed_model", "observed", "observed", "observed"]);
    expect(card.querySelectorAll(".labelled .chip")).toHaveLength(5);
    expect(card).toHaveTextContent(`D ${Math.round(g.D.value!).toLocaleString("en-US")} min attributed (data)`);
    expect(card).toHaveTextContent(`M, baseline ${Math.round(g.M.value!).toLocaleString("en-US")} min attributed (model)`);
    expect(card).toHaveTextContent("Control band");
  });

  it("can be read from the keyboard, hour by hour, with a live text summary", async () => {
    await renderPage();
    const chart = section("series").querySelector<SVGSVGElement>("svg.chart-canvas")!;
    expect(chart).toHaveAttribute("tabindex", "0");
    fireEvent.focus(chart);
    expect(document.querySelector('[data-chart-card="2023-01-11T12:00:00Z"]')).not.toBeNull(); // the first hour of the window
    fireEvent.keyDown(chart, { key: "ArrowRight" });
    expect(document.querySelector('[data-chart-card="2023-01-11T13:00:00Z"]')).not.toBeNull();
    const live = section("series").querySelector('[aria-live="polite"]')!;
    expect(live.textContent).toMatch(/^2023-01-11 13:00Z: D [\d,]+ min \(attributed \(data\)\); M [\d,]+ min \(attributed \(model\)\); control band/);
    fireEvent.keyDown(chart, { key: "Home" });
    expect(live.textContent).toContain("outside the summary window");
  });

  it("overlays a selected variant's M", async () => {
    await renderPage({ variant: "ground_stop_S2" });
    const chart = section("series").querySelector<SVGSVGElement>("svg.chart-canvas")!;
    expect(chart.querySelector('[data-series="overlay"]')?.getAttribute("d")).toMatch(/^M/);
    fireEvent.mouseEnter(chart.querySelector('rect.hover-column[data-hour="2023-01-11T13:00:00Z"]')!);
    expect(document.querySelector('[data-chart-card="2023-01-11T13:00:00Z"]')).toHaveTextContent("M, ground_stop_S2");
    expect(screen.getByRole("link", { name: "Overlay ground_stop_S2" })).toHaveAttribute("aria-current", "true");
    expect(screen.getAllByRole("link", { name: /^Overlay / })).toHaveLength(5); // every other variant can be overlaid
  });

  it("switches metric and flights with links", async () => {
    await renderPage({ metric: "per_departure", flights: "excluded" });
    expect(screen.getByRole("link", { name: "Per scheduled departure" })).toHaveAttribute("aria-current", "true");
    expect(screen.getByRole("link", { name: "Excluding position-unknown" })).toHaveAttribute("aria-current", "true");
    expect(screen.getByRole("link", { name: "Total minutes" })).toHaveAttribute("href", "/validation?flights=excluded");
    const row = section("series").querySelector('tr[data-series-row="2023-01-11T13:00:00Z"]')!;
    const d = BASELINE.positions.excluded.hourly_network.find((h) => h.hour_utc === "2023-01-11T13:00:00Z")!.excess_departure_delay_minutes_per_scheduled_departure.D;
    expect(row).toHaveTextContent(d.value!.toFixed(2));
  });

  it("has the series as a text table, every column labelled once", async () => {
    await renderPage({ variant: "ground_stop_S2" });
    const table = section("series").querySelector<HTMLElement>("table.series-table")!;
    expect(table.querySelectorAll("tbody tr[data-series-row]")).toHaveLength(BASELINE.positions.included.hourly_network.length);
    const gaps = [...table.querySelectorAll("tbody tr[data-series-gap]")];
    expect(gaps.map((g) => g.textContent)).toEqual(["2023-01-11 00:00Z to 04:00ZNo hourly row in the record; drawn as a gap, not as zero."]);
    expect(gaps[0]!.nextElementSibling).toHaveAttribute("data-series-row", "2023-01-11T04:00:00Z");
    const labels = [...table.querySelectorAll("thead [data-column-label]")].map((h) => h.getAttribute("data-column-label"));
    expect(labels).toEqual(["observed", "observed", "observed", "observed", "attributed_data", "attributed_model", "attributed_model"]);
    expect(table.querySelectorAll("tbody .chip")).toHaveLength(0);
    expect(unlabelledValues(table)).toEqual([]);
  });
});

describe("totals", () => {
  it("shows totals and per-departure values for the selected variant, misses as prominent as matches", async () => {
    await renderPage({ variant: "ground_stop_S2" });
    const table = section("totals").querySelector<HTMLElement>('table[data-totals="ground_stop_S2"]')!;
    const raw = table.querySelector('tr[data-totals-row="total_excess_departure_delay_minutes"]')!;
    const t = S2.positions.included.network_window_totals.total_excess_departure_delay_minutes;
    expect(raw).toHaveTextContent(Math.round(t.M.value!).toLocaleString("en-US"));
    expect(raw).toHaveTextContent(`\u2212${Math.abs(t.percentage_error.value! * 100).toFixed(1)}%`);
    const cells = [...raw.querySelectorAll("td .labelled-value")];
    expect(new Set(cells.map((c) => c.className)).size).toBe(1); // E, R and the percentage error look like D and M
    expect([...table.querySelectorAll("thead [data-column-label]")].map((h) => h.getAttribute("data-column-label"))).toEqual([
      "observed", "observed", "attributed_data", "attributed_model", "residual", "residual", "residual",
    ]); // fmt: skip
    // nothing recovered within the window, so the recovery row is one line, as on the Overview
    const recovery = section("totals").querySelector('[data-hour="recovery"]')!;
    expect(Object.values(S2.positions.included.recovery_hour_utc).every((v) => v === NOT_RECOVERED)).toBe(true);
    expect(recovery.textContent).toBe("Recovery hourNot recovered within summary window (observed and modelled, total and per departure)");
    expect(recovery.querySelectorAll(".hour-item")).toHaveLength(1);
  });

  it("puts the six cohort counts beside the totals, for the incident and each control day", async () => {
    await renderPage();
    const counts = section("totals").querySelector<HTMLElement>('table[data-counts="window"]')!;
    const rows = [...counts.querySelectorAll<HTMLElement>("tr[data-counts-row]")].map((r) => r.getAttribute("data-counts-row"));
    expect(rows).toEqual(["Jan 11", ...BASELINE.control_days.used]);
    const head = [...counts.querySelectorAll("thead th")].map((h) => h.textContent);
    expect(head.slice(1, 7).map((h) => h!.split(" ")[0])).toEqual(["scheduled", "cancelled", "operated", "diverted", "missing", "eligible"]);
    const jan11 = counts.querySelector('tr[data-counts-row="Jan 11"]')!;
    const c = BASELINE.positions.included.network_window_totals.counts.incident;
    expect(jan11).toHaveTextContent(c.scheduled!.value!.toLocaleString("en-US"));
    expect(unlabelledValues(section("totals"))).toEqual([]);
  });
});

describe("airport states", () => {
  it("shows the regenerate instruction when the run artifacts are absent", async () => {
    await renderPage();
    const notices = within(section("states")).getAllByRole("status");
    expect(notices).toHaveLength(2);
    expect(within(notices[0]!).getByText("python -m eventweft.runs.regenerate").tagName).toBe("CODE");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("draws the state strip and queue length for both runs, with the transitions as a table", async () => {
    await renderPage({}, withFull());
    const figures = [...section("states").querySelectorAll<HTMLElement>("figure[data-states]")];
    expect(figures.map((f) => f.getAttribute("data-states"))).toEqual(["Ground-stop run", "No-ground-stop run"]);
    const outage = figures[0]!;
    // one segment per run of equal states, straight from the recorded samples
    const samples = (full.statesOutage.body as { airports: { samples: { state: string }[] }[] }).airports[0]!.samples;
    const expected = samples.filter((s, i) => i === 0 || samples[i - 1]!.state !== s.state).map((s) => s.state);
    const states = [...outage.querySelectorAll("rect[data-state]")].map((r) => r.getAttribute("data-state"));
    expect(states).toEqual(expected);
    expect(states[0]).toBe("disrupted");
    expect(new Set(states)).toEqual(new Set(["disrupted", "recovering", "restored"]));
    expect(outage.querySelector("svg")!.getAttribute("aria-label")).toContain("disrupted from 12:15Z");
    const rows = [...outage.querySelectorAll<HTMLElement>("tr[data-transition]")].map((r) => r.getAttribute("data-transition"));
    expect(rows).toEqual(expected);
    expect([...outage.querySelectorAll("thead [data-column-label]")].map((h) => h.getAttribute("data-column-label"))).toEqual(["modelled"]);
    expect(outage).toHaveTextContent("Recovery (no active stop and an empty queue): 2023-01-11 17:45Z");
    expect(unlabelledValues(section("states"))).toEqual([]);
    expect(screen.getByRole("combobox", { name: "Airport" })).toHaveValue("ATL");
  });
});

describe("control-day decisions", () => {
  it("lists all six candidate days with the decision, the reason and the source", async () => {
    await renderPage();
    const rows = [...section("control-days").querySelectorAll<HTMLElement>("tr[data-decision]")];
    expect(rows.map((r) => r.getAttribute("data-decision"))).toEqual(["2023-01-04", "2023-01-18", "2023-01-25", "2023-02-01", "2023-02-08", "2023-02-15"]);
    const decision = (day: string) => section("control-days").querySelector(`tr[data-decision="${day}"]`)!;
    expect(decision("2023-01-04")).toHaveTextContent("excluded");
    expect(decision("2023-01-04")).toHaveTextContent("no");
    expect(decision("2023-01-25")).toHaveTextContent("flagged");
    expect(decision("2023-01-25")).toHaveTextContent("yes, marked");
    expect(within(decision("2023-02-01") as HTMLElement).getByRole("link")).toHaveAttribute("href", expect.stringContaining("investing.com"));
    expect(within(decision("2023-01-25") as HTMLElement).getByRole("link")).toHaveAttribute("rel", "noopener noreferrer");
    expect(decision("2023-01-18")).toHaveTextContent("none needed");
  });
});

describe("the mechanism comparison", () => {
  it("says how to regenerate when the full validation results are absent", async () => {
    await renderPage();
    const notice = within(section("mechanism")).getByRole("status");
    expect(notice).toHaveTextContent("full validation results not present");
    expect(within(notice).getByText("python -m eventweft.validation.run").tagName).toBe("CODE");
  });

  it("shows the observed diagnostic and the modelled components as two separate panels, with nothing computed between them", async () => {
    await renderPage({}, withFull());
    const s = section("mechanism");
    expect(within(s).getByRole("heading", { level: 2 })).toHaveTextContent("Approximate mechanism comparison \u2014 not causal proof");
    const observed = s.querySelector<HTMLElement>('[data-panel="observed"]')!;
    const modelled = s.querySelector<HTMLElement>('[data-panel="modelled"]')!;
    expect(observed).toHaveTextContent("Observed delay-cause diagnostic \u2014 not causal proof");
    expect(observed).toHaveTextContent("NAS delay covers more than ground stops.");
    const causeLabels = Object.fromEntries([...observed.querySelectorAll<HTMLElement>("tr[data-cause]")].map((r) => [r.getAttribute("data-cause"), r.querySelector("td .labelled")!.getAttribute("data-label")]));
    expect(causeLabels).toEqual({ CarrierDelay: "not_attributed", WeatherDelay: "not_attributed", SecurityDelay: "not_attributed", NASDelay: "attributed_data", LateAircraftDelay: "attributed_data" });
    const panels = full.panels.body as Panels;
    const hold = modelled.querySelector('tr[data-component="outage_hold"]')!;
    expect(hold).toHaveTextContent(Math.round(panels.modelled.network_window_totals.outage_hold!.m.value! / 60).toLocaleString("en-US")); // shown in minutes
    expect(new Set([...modelled.querySelectorAll("td .labelled")].map((l) => l.getAttribute("data-label")))).toEqual(new Set(["attributed_model"]));
    // the two panels share no table and no axis; no element holds values from both
    expect(observed.contains(modelled)).toBe(false);
    for (const table of s.querySelectorAll("table")) {
      const labels = new Set([...table.querySelectorAll("td .labelled")].map((l) => l.getAttribute("data-label")));
      expect(labels.has("attributed_model") && (labels.has("not_attributed") || labels.has("attributed_data"))).toBe(false);
    }
    expect(s.querySelectorAll("svg")).toHaveLength(0);
    expect(unlabelledValues(s)).toEqual([]);
  });
});

describe("run records", () => {
  it("lists every run with its config hash, dataset hashes, engine version and seed, and says when artifacts are absent", async () => {
    await renderPage();
    const s = section("runs");
    const rows = [...s.querySelectorAll<HTMLElement>("tr[data-run]")];
    expect(rows).toHaveLength(fresh.runs.length);
    const first = fresh.runs[0]!.body as { id: string; engine_version: string; config_sha256: string };
    const row = s.querySelector(`tr[data-run="${first.id}"]`)!;
    expect(row).toHaveTextContent(first.engine_version);
    expect(row).toHaveTextContent(first.config_sha256.slice(0, 12));
    expect(row).toHaveTextContent("none (deterministic)");
    expect(row).toHaveTextContent("run artifacts not present");
    expect(within(s).queryAllByRole("button", { name: "Re-run and verify" })).toHaveLength(0);
    expect(within(s).getAllByRole("status")[0]).toHaveTextContent("python -m eventweft.runs.regenerate");
    expect(s).toHaveTextContent(`Dataset SHA-256s (the same for all ${fresh.runs.length} runs)`);
    expect(s).toHaveTextContent("normalized/2023-01-11.parquet");
    expect(unlabelledValues(s)).toEqual([]);
  });

  it("re-runs and verifies through the API, and shows byte-identical", async () => {
    await renderPage({}, withFull());
    const row = section("runs").querySelector<HTMLElement>(`tr[data-run="${base.no_outage_run_id}"]`)!;
    const button = within(row).getByRole("button", { name: "Re-run and verify" });
    await act(async () => fireEvent.click(button));
    expect(okVerify).toHaveBeenCalledWith(base.no_outage_run_id);
    const result = row.querySelector("[data-byte-identical]")!;
    expect(result).toHaveAttribute("data-byte-identical", "true");
    expect(result).toHaveTextContent(`Byte-identical: stored ${(full.verify.body as VerifyResult).stored_result_sha256.slice(0, 12)}`);
    expect(result).toHaveTextContent("matches the frozen record");
  });

  it("shows a mismatch, and a missing-artifacts answer, as they are", async () => {
    const differ = vi.fn(async (): Promise<ApiResult<VerifyResult>> => ({
      kind: "ok", data: { ...(full.verify.body as VerifyResult), byte_identical: false, rerun_result_sha256: "0".repeat(64), matches_frozen_record: true },
    })); // fmt: skip
    await renderPage({}, withFull(), differ);
    const row = section("runs").querySelector<HTMLElement>(`tr[data-run="${base.no_outage_run_id}"]`)!;
    await act(async () => fireEvent.click(within(row).getByRole("button", { name: "Re-run and verify" })));
    expect(row.querySelector("[data-byte-identical]")).toHaveAttribute("data-byte-identical", "false");
    expect(row).toHaveTextContent("Not byte-identical");
  });

  it("shows the regenerate instruction when the API answers that the run artifacts are gone", async () => {
    const missing = vi.fn(async (): Promise<ApiResult<VerifyResult>> => ({
      kind: "missing", path: `/runs/${base.outage_run_id}/verify`, detail: "run artifacts not present; regenerate with python -m eventweft.runs.regenerate",
    })); // fmt: skip
    await renderPage({}, withFull(), missing);
    const row = section("runs").querySelector<HTMLElement>(`tr[data-run="${base.outage_run_id}"]`)!;
    await act(async () => fireEvent.click(within(row).getByRole("button", { name: "Re-run and verify" })));
    expect(within(row).getByRole("status")).toHaveTextContent("run artifacts not present");
    expect(row.querySelector("[data-byte-identical]")).toBeNull();
  });
});

describe("limitations", () => {
  it("renders docs/limitations.md and the record's assumed rules and excluded control days", async () => {
    await renderPage();
    const s = section("limitations");
    const doc = s.querySelector<HTMLElement>('[data-doc="docs/limitations.md"]')!;
    expect([...doc.querySelectorAll("h3")].map((h) => h.textContent)).toEqual(["Data", "Validation window", "Calibration", "Model"]);
    expect(doc.querySelector("li strong")).toHaveTextContent("Airport time zone override (PBI).");
    expect(doc).toHaveTextContent("Excess delay before 12:00Z is outside the modelled window.");
    const kinds = [...s.querySelectorAll<HTMLElement>(".record-limitations li")].map((l) => l.getAttribute("data-kind"));
    expect(kinds.filter((k) => k === "excluded_control_day")).toHaveLength(2);
    expect(kinds).toContain("assumed_rule");
  });
});

describe("the whole page", () => {
  it("keeps every number labelled, with or without the optional artifacts", async () => {
    await renderPage();
    expect(unlabelledValues(document.body)).toEqual([]);
    document.body.innerHTML = "";
    await renderPage({ variant: "ground_stop_S2", metric: "per_departure" }, withFull());
    expect(unlabelledValues(document.body)).toEqual([]);
  });
});
