/** Dependency Network rendered from the recorded API responses (test/fixtures/api). */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { NetworkView } from "@/components/network/NetworkView";
import { compareRows, toRows } from "@/lib/flights";
import { contrastRatio } from "@/lib/labels";
import {
  BINS,
  binOf,
  buildModel,
  DEFAULTS,
  fillFor,
  hrefWith,
  loadNetworkPage,
  parseParams,
  project,
  regionOf,
  type AirportDetail,
  type Network,
  type NetworkParams,
  type ValidationDetail,
} from "@/lib/network";

import artifactsMissing from "./fixtures/api/artifacts_missing.json";
import { BASE, fresh, full, json, recordedFetcher, type Recording } from "./recorded";

const NETWORK = fresh.network.body as Network;
const DETAIL = fresh.validationDetail.body as ValidationDetail;
const AIRPORT = "AUS";
const TAIL = (full.tail.body as { tail: string }).tail;
const CANVAS_BG = "#060a14";
const PLACED = new Set(NETWORK.nodes.filter((n) => n.location.lat).map((n) => n.iata));
/** Edges between two placed airports with at least `min` rotation links, counted straight from the recorded network. */
const drawable = (min: number) =>
  NETWORK.edges.filter((e) => PLACED.has(e.source.slice(8)) && PLACED.has(e.target.slice(8)) && (e.parameters.rotation_links.value ?? 0) >= min).length;

function params(change: Partial<NetworkParams> = {}): NetworkParams {
  return { ...DEFAULTS, ...change };
}

async function renderNetwork(change: Partial<NetworkParams> = {}, override: Record<string, Response | Recording> = {}) {
  const p = params(change);
  const data = await loadNetworkPage(p, recordedFetcher(override), BASE);
  render(<NetworkView data={data} params={p} />);
  return data;
}

const nodeLinks = () => [...document.querySelectorAll<SVGAElement>("a[data-node]")];
const edgePaths = () => [...document.querySelectorAll<SVGPathElement>("path[data-edge]")];

describe("URL state", () => {
  it("parses and writes the view state, leaving defaults out", () => {
    expect(parseParams({})).toEqual(DEFAULTS);
    const p = parseParams({ view: "all", colour: "M", threshold: "12", airport: "atl", edge: "flow:ATL>DFW", tail: "n216nn" });
    expect(p).toEqual({ view: "all", colour: "M", threshold: 12, airport: "ATL", edge: "flow:ATL>DFW", tail: "N216NN" });
    expect(parseParams({ threshold: "-3", airport: "<script>", edge: "nope" })).toEqual(DEFAULTS);
    expect(hrefWith(DEFAULTS)).toBe("/network");
    const href = hrefWith(p);
    expect(parseParams(Object.fromEntries(new URL(href, "http://x").searchParams))).toEqual(p);
    expect(hrefWith(params({ threshold: 9 }))).toBe("/network"); // the threshold applies to the all-airports view only
  });
});

describe("layout", () => {
  it("puts airports outside the contiguous US into their regions", () => {
    expect(regionOf(33.64, -84.43)).toBe("conus"); // ATL
    expect(regionOf(61.17, -150.0)).toBe("alaska"); // ANC
    expect(regionOf(51.88, -176.64)).toBe("alaska"); // ADK
    expect(regionOf(21.32, -157.92)).toBe("hawaii"); // HNL
    expect(regionOf(13.48, 144.8)).toBe("pacific"); // GUM
    expect(regionOf(-14.33, -170.71)).toBe("pacific"); // PPG
    expect(regionOf(18.44, -66.0)).toBe("caribbean"); // SJU
    expect(regionOf(24.56, -81.76)).toBe("conus"); // EYW
  });

  it("keeps every airport inside its region's box, west to the left and north at the top", () => {
    const pts = NETWORK.nodes.filter((n) => n.location.lat).map((n) => ({ iata: n.iata, lat: n.location.lat!.value!, lon: n.location.lon!.value! }));
    const { positions, boxes } = project(pts);
    expect(boxes.map((b) => b.region)).toEqual(["conus", "alaska", "hawaii", "pacific", "caribbean"]);
    for (const [, p] of positions) {
      const box = boxes.find((b) => b.region === p.region)!;
      expect(p.x).toBeGreaterThanOrEqual(box.x);
      expect(p.x).toBeLessThanOrEqual(box.x + box.w);
      expect(p.y).toBeGreaterThanOrEqual(box.y);
      expect(p.y).toBeLessThanOrEqual(box.y + box.h);
    }
    expect(positions.get("SEA")!.x).toBeLessThan(positions.get("BOS")!.x);
    expect(positions.get("MSP")!.y).toBeLessThan(positions.get("MIA")!.y);
  });
});

describe("the drawn model", () => {
  it("shows the 30 reporting airports by default, and the rotation edges among them", () => {
    const model = buildModel(NETWORK, DETAIL, params());
    const reporting = DETAIL.positions.included.reporting_airports.airports!;
    expect(model.reportingSource).toBe("validation");
    expect(model.nodes.map((n) => n.iata).sort()).toEqual([...reporting].sort());
    expect(model.nodes).toHaveLength(30);
    expect(model.boxes.map((b) => b.region)).toEqual(["conus"]);
    const set = new Set(reporting);
    const expected = NETWORK.edges.filter(
      (e) => set.has(e.source.slice(8)) && set.has(e.target.slice(8)) && (e.parameters.rotation_links.value ?? 0) > 0,
    );
    expect(model.edges).toHaveLength(expected.length);
    expect(model.edges.length).toBe(770);
    const widths = [...model.edges].sort((a, b) => a.rotations - b.rotations).map((e) => e.width);
    expect(widths).toEqual([...widths].sort((a, b) => a - b)); // width grows with rotation links
  });

  it("shows every placed airport in the all-airports view, hides edges below the threshold, and lists PBI as not placed", () => {
    const model = buildModel(NETWORK, DETAIL, params({ view: "all", threshold: 5 }));
    expect(model.nodes).toHaveLength(NETWORK.nodes.length - 1);
    expect(model.unplaced).toEqual([{ iata: "PBI", note: "not listed in airportsdata; not placed" }]);
    expect(model.edges.every((e) => e.rotations >= 5)).toBe(true);
    expect(model.edges).toHaveLength(drawable(5));
    expect(model.edges.some((e) => e.source === "PBI" || e.target === "PBI")).toBe(false); // an unplaced airport draws no edges
    expect(model.hiddenBelowThreshold).toBe(drawable(1) - drawable(5));
    expect(buildModel(NETWORK, DETAIL, params({ view: "all", threshold: 20 })).edges).toHaveLength(drawable(20));
  });

  it("colours nodes by D or M per scheduled departure from the baseline record, with undefined kept as undefined", () => {
    const d = buildModel(NETWORK, DETAIL, params());
    const m = buildModel(NETWORK, DETAIL, params({ colour: "M" }));
    const window = new Map(DETAIL.positions.included.airports_over_window.map((a) => [a.airport, a.excess_departure_delay_minutes_per_scheduled_departure]));
    for (const n of d.nodes) {
      expect(n.value).toEqual(window.get(n.iata)!.D);
      expect(n.value.label).toBe("attributed_data");
      expect(n.fill).toBe(fillFor(window.get(n.iata)!.D.value));
    }
    for (const n of m.nodes) expect(n.value.label).toBe("attributed_model");
    const none = buildModel(NETWORK, null, params());
    expect(none.reportingSource).toBe("computed");
    expect(none.nodes.map((n) => n.iata).sort()).toEqual([...DETAIL.positions.included.reporting_airports.airports!].sort()); // same rule
    expect(none.nodes.every((n) => n.value.value === null)).toBe(true);
  });

  it("bins values on shared, readable colours", () => {
    expect(binOf(-3)).toBe(0);
    expect(binOf(0)).toBe(1);
    expect(binOf(14.99)).toBe(1);
    expect(binOf(15)).toBe(2);
    expect(binOf(763)).toBe(5);
    expect(binOf(null)).toBeNull();
    for (const b of BINS) expect(contrastRatio(b.colour, CANVAS_BG)).toBeGreaterThanOrEqual(3); // WCAG 1.4.11 for graphics
  });
});

describe("the network view", () => {
  it("draws the reporting airports as keyboard-reachable links with a full text name", async () => {
    await renderNetwork();
    const links = nodeLinks();
    expect(links).toHaveLength(30);
    const atl = links.find((a) => a.getAttribute("data-node") === "ATL")!;
    expect(atl.getAttribute("href")).toBe("/network?airport=ATL#details");
    expect(atl).not.toHaveAttribute("tabindex");
    const name = atl.getAttribute("aria-label")!;
    expect(name).toMatch(/^ATL: [\d,]+ scheduled departures \(observed\); D [\u2212\d.,]+ min \/ scheduled departure \(attributed \(data\)\); [\d,]+ position-unknown departures \(modelled\)$/);
    expect(edgePaths()).toHaveLength(770);
    const edgeLink = edgePaths()[0]!.closest("a")!;
    expect(edgeLink).toHaveAttribute("tabindex", "-1"); // keyboard users reach edges through the edge table
  });

  it("has a legend whose ranges go through the label component, and switches with the colour toggle", async () => {
    await renderNetwork();
    const legend = screen.getByRole("heading", { name: /Node colour: D: observed excess/ }).closest("section")!;
    expect(legend.querySelectorAll("li[data-bin]")).toHaveLength(BINS.length + 1);
    expect(within(legend).getAllByText("attributed (data)")).toHaveLength(BINS.length);
    expect(legend.querySelector('li[data-bin="1"]')).toHaveTextContent("0.00 to under 15.00 min / scheduled departure");
    expect(legend.querySelector('li[data-bin="0"]')).toHaveTextContent("below 0.00");
    expect(legend.querySelector('li[data-bin="5"]')).toHaveTextContent("100.00 or more");
    expect(screen.getByRole("link", { name: "Colour by M" })).toHaveAttribute("href", "/network?colour=M");
    expect(screen.getByRole("link", { name: "Colour by D" })).toHaveAttribute("aria-current", "true");
  });

  it("uses M and its label when coloured by M", async () => {
    await renderNetwork({ colour: "M" });
    const legend = screen.getByRole("heading", { name: /Node colour: M: modelled excess/ }).closest("section")!;
    expect(within(legend).getAllByText("attributed (model)")).toHaveLength(BINS.length);
    expect(nodeLinks()[0]!.getAttribute("aria-label")).toContain("(attributed (model))");
  });

  it("offers the same data as text tables, every number labelled", async () => {
    await renderNetwork();
    const rows = [...document.querySelectorAll<HTMLElement>("tr[data-airport-row]")];
    expect(rows).toHaveLength(30);
    const atl = rows.find((r) => r.getAttribute("data-airport-row") === "ATL")!;
    const labels = [...atl.querySelectorAll(".labelled")].map((l) => l.getAttribute("data-label"));
    expect(labels).toEqual(["observed", "attributed_data", "attributed_model", "modelled", "observed"]);
    expect(within(atl).getByRole("link", { name: "ATL" })).toHaveAttribute("href", "/network?airport=ATL#details");
    expect(document.querySelectorAll("tr[data-edge-row]")).toHaveLength(0); // the edge table renders its rows only when opened
    const show = screen.getByRole("button", { name: "Show the edges as a table" });
    expect(show).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(show);
    expect(screen.getByRole("button", { name: "Hide the edges as a table" })).toHaveAttribute("aria-expanded", "true");
    expect(document.querySelectorAll("tr[data-edge-row]")).toHaveLength(770);
    const edgeRow = document.querySelector<HTMLElement>("tr[data-edge-row]")!;
    expect(within(edgeRow).getByRole("link").getAttribute("href")).toMatch(/^\/network\?edge=flow%3A[A-Z]{3}%3E[A-Z]{3}#details$/);
  });

  it("shows the all-airports view with the threshold control and the insets", async () => {
    await renderNetwork({ view: "all" });
    expect(screen.getByRole("button", { name: "Show the airports as a table" })).toHaveAttribute("aria-expanded", "false"); // closed in this view
    expect(nodeLinks()).toHaveLength(NETWORK.nodes.length - 1);
    expect(edgePaths()).toHaveLength(drawable(5));
    expect(screen.getByRole("spinbutton", { name: /Hide edges with fewer rotation links than/ })).toHaveValue(5);
    expect(document.body).toHaveTextContent("Not placed: PBI (not listed in airportsdata; not placed).");
    for (const region of ["Alaska", "Hawaii", "Pacific (Guam, Saipan, American Samoa)", "Caribbean (Puerto Rico, US Virgin Islands)"]) {
      expect(document.querySelector(".network-canvas")).toHaveTextContent(region);
    }
  });
});

describe("the airport drill-down", () => {
  it("lists the airport's departures with position-unknown counts, and says how to get simulated values", async () => {
    await renderNetwork({ airport: AIRPORT });
    const panel = document.querySelector<HTMLElement>(`[data-airport-panel="${AIRPORT}"]`)!;
    const detail = fresh.airport.body as AirportDetail;
    expect(panel.querySelector('[data-field="position-unknown"] .labelled')).toHaveAttribute("data-label", "modelled");
    expect(panel.querySelector('[data-field="position-unknown"]')).toHaveTextContent(String(detail.counts.position_unknown_departures.value));
    expect(within(panel).getByRole("status")).toHaveTextContent("run artifacts not present");
    expect(within(within(panel).getByRole("status")).getByText("python -m eventweft.runs.baseline").tagName).toBe("CODE");
    const rows = panel.querySelectorAll("tr[data-flight]");
    expect(rows).toHaveLength(Math.min(50, detail.departures.length));
    expect(rows[0]).toHaveTextContent("not available");
    expect(panel).toHaveTextContent("Departure capacity dependency");
    const unknown = detail.departures.filter((f) => f.position_unknown).length;
    expect(unknown).toBe(detail.counts.position_unknown_departures.value);
  });

  it("shows simulated departures and delay components when the run artifacts are present, and sorts", async () => {
    await renderNetwork({ airport: AIRPORT }, { [full.airport.url]: full.airport });
    const panel = document.querySelector<HTMLElement>(`[data-airport-panel="${AIRPORT}"]`)!;
    expect(within(panel).queryByRole("status")).not.toBeInTheDocument();
    const first = panel.querySelector<HTMLElement>("tr[data-flight]")!;
    const labels = [...first.querySelectorAll(".labelled")].map((l) => l.getAttribute("data-label"));
    expect(labels).toEqual(["observed", "modelled", "attributed_model", "attributed_model", "attributed_model", "attributed_model"]);
    const header = within(panel).getByRole("button", { name: "Simulated departure (ground stop)" });
    fireEvent.click(header);
    expect(header.closest("th")).toHaveAttribute("aria-sort", "ascending");
    const delays = () =>
      [...panel.querySelectorAll<HTMLElement>("tr[data-flight]")].map((r) => r.querySelectorAll("td")[3]!.querySelector(".labelled-value")?.textContent ?? "");
    const asc = delays();
    fireEvent.click(header);
    expect(header.closest("th")).toHaveAttribute("aria-sort", "descending");
    expect(delays()).not.toEqual(asc);
    const detail = full.airport.body as AirportDetail;
    const top = [...toRows(detail.departures).rows].sort((a, b) => compareRows(a, b, "simulated", -1))[0]!;
    expect(panel.querySelector("tr[data-flight]")).toHaveAttribute("data-flight", top.id);
  });

  it("keeps undefined values last when sorting either way", () => {
    const { rows, templates } = toRows((full.airport.body as AirportDetail).departures);
    const removed = rows.find((r) => !r.sim)!;
    const kept = rows.find((r) => r.sim)!;
    expect(compareRows(removed, kept, "simulated", 1)).toBeGreaterThan(0);
    expect(compareRows(removed, kept, "simulated", -1)).toBeGreaterThan(0);
    // the column labels come from the API values, not from the client
    expect(templates).toEqual({
      observed: { label: "observed", unit: "minutes" },
      delay: { label: "modelled", unit: "minutes" },
      component: { label: "attributed_model", unit: "minutes" },
    });
  });
});

describe("the tail chain", () => {
  it("shows the rotation chain, observed against simulated, when the run artifacts are present", async () => {
    await renderNetwork({ airport: AIRPORT, tail: TAIL }, { [full.tail.url]: full.tail, [full.airport.url]: full.airport });
    const panel = document.querySelector<HTMLElement>(`[data-tail-panel="${TAIL}"]`)!;
    const chain = (full.tail.body as { chain: unknown[] }).chain;
    expect(panel.querySelectorAll("tr[data-chain-flight]")).toHaveLength(chain.length);
    const row = panel.querySelector<HTMLElement>("tr[data-chain-flight]")!;
    expect(row.querySelectorAll("td")).toHaveLength(6);
    expect([...row.querySelectorAll(".labelled")].map((l) => l.getAttribute("data-label"))).toContain("modelled");
    expect(panel).toHaveTextContent("observed times are BTS; simulated times are modelled");
  });

  it("shows the regenerate instruction when the run artifacts are absent", async () => {
    await renderNetwork({ airport: AIRPORT, tail: TAIL }, { [`/incidents/faa-notam-2023-01-11/network/tail/${TAIL}`]: json(404, artifactsMissing.body) });
    const section = screen.getByRole("region", { name: `Aircraft ${TAIL}` });
    expect(within(section).getByRole("status")).toHaveTextContent("run artifacts not present");
    expect(within(section).getByText("python -m eventweft.runs.baseline").tagName).toBe("CODE");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("the edge inspector", () => {
  it("shows the edge's type, parameters, classification and evidence", async () => {
    const edge = buildModel(NETWORK, DETAIL, params()).edges.at(-1)!; // the most rotation links
    await renderNetwork({ edge: edge.id });
    const inspector = document.querySelector<HTMLElement>(`[data-inspector="${edge.id}"]`)!;
    expect(inspector).toHaveTextContent(`Edge ${edge.source} to ${edge.target}`);
    expect(inspector).toHaveTextContent("aircraft flow");
    expect(inspector).toHaveTextContent("reported");
    const values = [...inspector.querySelectorAll(".labelled")];
    expect(values.map((v) => v.getAttribute("data-label"))).toEqual(["observed", "modelled"]);
    expect(values[1]).toHaveTextContent(String(edge.rotations));
    expect(inspector).toHaveTextContent("BTS Reporting Carrier On-Time Performance, normalized, 2023-01-11");
    expect(inspector).toHaveTextContent("SHA-256");
    expect(document.querySelector(`path[data-edge="${edge.id}"]`)).toHaveClass("edge-selected");
  });
});
