/** Dependency Network rendered from the recorded API responses (test/fixtures/api). */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { NetworkView } from "@/components/network/NetworkView";
import { compareRows, toRows } from "@/lib/flights";
import { contrastRatio } from "@/lib/labels";
import {
  ASSUMED_WIDTH,
  binOf,
  buildModel,
  CANVAS,
  DEFAULT_THRESHOLD,
  DEFAULTS,
  DIVERGING,
  fillFor,
  hrefWith,
  inNortheast,
  LABEL_FONT,
  labelFont,
  labelSize,
  loadNetworkPage,
  MIN_LABEL_PX,
  ZOOM_SIZE,
  parseParams,
  placeLabels,
  project,
  regionOf,
  SEQUENTIAL,
  type AirportDetail,
  type Network,
  type NetworkParams,
  type ValidationDetail,
} from "@/lib/network";

import artifactsMissing from "./fixtures/api/artifacts_missing.json";
import { unlabelledValues } from "./label-rules";
import { BASE, fresh, full, json, recordedFetcher, type Recording } from "./recorded";

// These tests render whole pages and read thousands of snapshot files: on a busy machine they can pass 5 s, vitest's default.
// The longer limit is for this file only; the global timeout is unchanged (vitest.config.mts).
vi.setConfig({ testTimeout: 30_000 });

const NETWORK = fresh.network.body as Network;
const DETAIL = fresh.validationDetail.body as ValidationDetail;
const AIRPORT = "AUS";
const TAIL = (full.tail.body as { tail: string }).tail;
const CANVAS_BG = "#060a14";
const REPORTING = new Set(DETAIL.positions.included.reporting_airports.airports!);
const PLACED = new Set(NETWORK.nodes.filter((n) => n.location.lat).map((n) => n.iata));

/** Edges between two shown airports with at least `min` rotation links, counted straight from the recorded network. */
function drawable(min: number, among: Set<string> = PLACED): number {
  return NETWORK.edges.filter((e) => among.has(e.source.slice(8)) && among.has(e.target.slice(8)) && (e.parameters.rotation_links.value ?? 0) >= min).length;
}

/** View state as the URL parser gives it: a view without an explicit threshold gets that view's default. */
function params(change: Partial<NetworkParams> = {}): NetworkParams {
  return { ...DEFAULTS, threshold: DEFAULT_THRESHOLD[change.view ?? "reporting"], ...change };
}

async function renderNetwork(change: Partial<NetworkParams> = {}, override: Record<string, Response | Recording> = {}) {
  const p = params(change);
  const data = await loadNetworkPage(p, recordedFetcher(override), BASE);
  render(<NetworkView data={data} params={p} />);
  return data;
}

/** The canvases measure themselves with getBoundingClientRect and a ResizeObserver; jsdom has neither, so stub both. */
function measuredWidths(main: number, zoom: number): void {
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    const width = this.classList.contains("zoom-canvas") ? zoom : this.classList.contains("network-canvas") ? main : 0;
    return { width, height: 0, x: 0, y: 0, top: 0, left: 0, right: width, bottom: 0, toJSON: () => ({}) } as DOMRect;
  });
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} unobserve() {} });
}
afterEach(() => vi.unstubAllGlobals());
const mainSvg = () => document.querySelector<SVGSVGElement>("svg.network-canvas:not(.zoom-canvas)")!;
const zoomSvg = () => document.querySelector<SVGSVGElement>("svg.zoom-canvas")!;

const nodeLinks = () => [...document.querySelectorAll<SVGAElement>("a[data-node]")];
const edgePaths = () => [...document.querySelectorAll<SVGPathElement>("path[data-edge]")];

/** CIE L* of a colour, for checking that scale steps are clearly separated in lightness. */
function lightness(hex: string): number {
  const lin = (c: number) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  const [r, g, b] = [1, 3, 5].map((i) => lin(parseInt(hex.slice(i, i + 2), 16) / 255)) as [number, number, number];
  const y = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return y > 216 / 24389 ? 116 * Math.cbrt(y) - 16 : (24389 / 27) * y;
}

describe("URL state", () => {
  it("parses and writes the view state, with a default threshold per view", () => {
    expect(parseParams({})).toEqual(DEFAULTS);
    expect(DEFAULTS.threshold).toBe(DEFAULT_THRESHOLD.reporting);
    expect(DEFAULT_THRESHOLD).toEqual({ reporting: 10, all: 5 });
    expect(parseParams({ view: "all" }).threshold).toBe(5);
    const p = parseParams({ view: "all", colour: "R", threshold: "12", airport: "atl", edge: "flow:ATL>DFW", tail: "n216nn" });
    expect(p).toEqual({ view: "all", colour: "R", threshold: 12, airport: "ATL", edge: "flow:ATL>DFW", tail: "N216NN" });
    expect(parseParams({ threshold: "-3", airport: "<script>", edge: "nope", colour: "X" })).toEqual(DEFAULTS);
    expect(hrefWith(DEFAULTS)).toBe("/network");
    expect(parseParams(Object.fromEntries(new URL(hrefWith(p), "http://x").searchParams))).toEqual(p);
    expect(hrefWith(params({ threshold: 4 }))).toBe("/network?threshold=4"); // the reporting view has a threshold too
    expect(hrefWith(params({ threshold: 4 }), { view: "all" })).toBe("/network?view=all"); // switching view resets it
    expect(hrefWith(params(), { colour: "R" })).toBe("/network?colour=R");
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

  it("places PBI from the override table, next to its Florida neighbours", () => {
    const pbi = NETWORK.nodes.find((n) => n.iata === "PBI")!;
    expect(pbi.location).toEqual({
      lat: { value: 26.6832, label: "observed", unit: "degrees latitude" },
      lon: { value: -80.0956, label: "observed", unit: "degrees longitude" },
      source: "override",
      note: "FAA airport data: Palm Beach International, West Palm Beach, Florida.",
    });
    const model = buildModel(NETWORK, DETAIL, params({ view: "all", threshold: 1 }));
    expect(model.unplaced).toEqual([]);
    const at = new Map(model.nodes.map((n) => [n.iata, n]));
    expect(Math.hypot(at.get("PBI")!.x - at.get("FLL")!.x, at.get("PBI")!.y - at.get("FLL")!.y)).toBeLessThan(20);
    expect(model.edges.some((e) => e.source === "PBI" || e.target === "PBI")).toBe(true); // placed with its edges
  });
});

describe("labels", () => {
  const rect = (x: number, y: number, s: string) => {
    const { w, h } = labelSize(s, LABEL_FONT.main);
    return { x: x - w / 2, y: y - h / 2, w, h };
  };

  it("scales both canvases to their containers: no fixed or minimum pixel width anywhere", async () => {
    await renderNetwork();
    for (const svg of document.querySelectorAll<SVGSVGElement>("svg.network-canvas")) {
      expect(svg.getAttribute("viewBox")).toMatch(/^0 0 \d+ \d+$/);
      expect(svg.getAttribute("width")).toBeNull();
      expect(svg.getAttribute("height")).toBeNull();
      expect(svg.style.width).toBe("");
      expect(svg.style.minWidth).toBe("");
    }
    // the stylesheet: the canvas is 100% of its container, and nothing around it sets a pixel width or minimum
    const css = readFileSync(join(__dirname, "..", "app", "globals.css"), "utf-8");
    const rules = [...css.matchAll(/([^{}]+)\{([^}]*)\}/g)].filter(([, sel]) => /network-canvas|zoom-canvas|canvas-wrap|canvas-row|network-figure|zoom-figure/.test(sel!));
    expect(rules.length).toBeGreaterThan(0);
    for (const [, sel, body] of rules) {
      expect(body, sel).not.toMatch(/(^|[\s;])(min-)?width:\s*\d+(\.\d+)?(px|rem|em)/);
    }
    expect(rules.find(([, sel]) => sel!.trim() === ".network-canvas")?.[2]).toMatch(/width:\s*100%/);
  });

  it("keeps airport codes at least 11 CSS px tall at every container width a 1024 to 1920 px window gives", async () => {
    // Before the canvas is measured (the server render), the font assumes the narrowest container.
    expect((labelFont("main", null) * ASSUMED_WIDTH.main) / CANVAS.width).toBeGreaterThanOrEqual(MIN_LABEL_PX);
    expect((labelFont("zoom", null) * ASSUMED_WIDTH.zoom) / ZOOM_SIZE.width).toBeGreaterThanOrEqual(MIN_LABEL_PX);
    for (const [main, zoom] of [[560, 200], [588, 220], [700, 260], [850, 320], [1152, 900]] as const) {
      cleanup();
      measuredWidths(main, zoom);
      await renderNetwork();
      for (const [svg, width, viewWidth, smallest] of [[mainSvg(), main, CANVAS.width, LABEL_FONT.main], [zoomSvg(), zoom, ZOOM_SIZE.width, LABEL_FONT.zoom]] as const) {
        const font = Number(svg.getAttribute("data-label-font"));
        expect(font).toBe(labelFont(svg === mainSvg() ? "main" : "zoom", width));
        expect(font).toBeGreaterThanOrEqual(smallest);
        expect((font * width) / viewWidth).toBeGreaterThanOrEqual(MIN_LABEL_PX);
        const labels = [...svg.querySelectorAll<SVGTextElement>("text.node-label")];
        expect(labels.length).toBeGreaterThan(0);
        for (const t of labels) expect(t.style.fontSize).toBe(`${font}px`);
      }
    }
  });

  it("puts every placed airport node and its label inside the SVG's visible viewBox", async () => {
    const east = ["ATL", "CLT", "MCO", "MIA", "BOS"]; // the airports the clipped canvas lost
    for (const [view, colour, widths] of [["reporting", "D", null], ["all", "R", null], ["reporting", "M", [588, 220]], ["all", "D", [1152, 320]]] as const) {
      cleanup();
      if (widths) measuredWidths(widths[0], widths[1]);
      const p = params({ view, colour });
      await renderNetwork({ view, colour });
      const model = buildModel(NETWORK, DETAIL, p);
      for (const svg of [mainSvg(), zoomSvg()]) {
        const [, , vw, vh] = svg.getAttribute("viewBox")!.split(" ").map(Number) as [number, number, number, number];
        const inside = (x0: number, y0: number, x1: number, y1: number) => x0 >= 0 && y0 >= 0 && x1 <= vw && y1 <= vh;
        const circles = [...svg.querySelectorAll<SVGCircleElement>("circle.node")];
        if (svg === mainSvg()) expect(circles).toHaveLength(model.nodes.length);
        for (const c of circles) {
          const [cx, cy, r] = ["cx", "cy", "r"].map((a) => Number(c.getAttribute(a))) as [number, number, number];
          expect(inside(cx - r, cy - r, cx + r, cy + r), `${view} node at ${cx},${cy}`).toBe(true);
        }
        for (const t of svg.querySelectorAll<SVGTextElement>("text.node-label")) {
          const font = Number.parseFloat(t.style.fontSize);
          const { w, h } = labelSize(t.textContent!, font);
          const cx = Number(t.getAttribute("x"));
          const cy = Number(t.getAttribute("y")) - font * 0.35; // drawn with its baseline 0.35 em below the centre
          expect(inside(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2), `${view} label ${t.textContent}`).toBe(true);
        }
        // every other text on the canvas (region names): start-anchored at x, baseline at y, 11 units (globals.css)
        for (const t of svg.querySelectorAll<SVGTextElement>("text:not(.node-label)")) {
          expect(t.getAttribute("text-anchor") ?? "start", t.textContent!).toBe("start");
          const font = Number.parseFloat(t.style.fontSize) || 11;
          const x = Number(t.getAttribute("x"));
          const y = Number(t.getAttribute("y"));
          const spans = [...t.querySelectorAll("tspan")];
          const lines = spans.length ? spans.map((s) => s.textContent!.trim()) : [t.textContent!];
          lines.forEach((line, i) => {
            const baseline = y + i * 1.15 * font; // later lines: dy 1.15em
            expect(inside(x, baseline - font, x + labelSize(line, font).w, baseline), `${view} text "${line}"`).toBe(true);
          });
        }
      }
      for (const iata of east) {
        const node = mainSvg().querySelector(`a[data-node="${iata}"] circle`);
        expect(node, `${view}: ${iata}`).not.toBeNull();
        expect(Number(node!.getAttribute("cx"))).toBeLessThanOrEqual(CANVAS.width);
      }
    }
  });
  const overlap = (a: ReturnType<typeof rect>, b: ReturnType<typeof rect>) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

  it("places labels without overlapping each other or any airport, inside the canvas", () => {
    for (const view of ["reporting", "all"] as const) {
      const model = buildModel(NETWORK, DETAIL, params({ view }));
      const rects = Object.entries(model.labels).map(([iata, p]) => ({ iata, r: rect(p.x, p.y, iata) }));
      for (let i = 0; i < rects.length; i++) {
        const a = rects[i]!.r;
        expect(a.x).toBeGreaterThanOrEqual(0);
        expect(a.x + a.w).toBeLessThanOrEqual(CANVAS.width);
        for (let j = i + 1; j < rects.length; j++) expect(overlap(a, rects[j]!.r), `${rects[i]!.iata} / ${rects[j]!.iata}`).toBe(false);
        for (const n of model.nodes) {
          const nx = Math.max(a.x, Math.min(n.x, a.x + a.w));
          const ny = Math.max(a.y, Math.min(n.y, a.y + a.h));
          expect((n.x - nx) ** 2 + (n.y - ny) ** 2).toBeGreaterThanOrEqual(n.r * n.r);
        }
      }
    }
  });

  it("labels every reporting airport, here or in the Northeast inset", () => {
    const model = buildModel(NETWORK, DETAIL, params());
    const shown = new Set([...Object.keys(model.labels), ...Object.keys(model.zoom!.labels)]);
    expect([...REPORTING].filter((a) => !shown.has(a))).toEqual([]);
    for (const iata of Object.keys(model.zoom!.labels)) expect(model.labels[iata]).toBeUndefined(); // one label per airport
  });

  it("draws a leader line when a label has to move away, and leaves out a label with no free spot", () => {
    // the area right around the airport is taken, so the label has to move out, with a leader line
    const placed = placeLabels([{ iata: "AAA", x: 100, y: 100, r: 5 }], new Set(["AAA"]), { x: 0, y: 0, w: 400, h: 400 }, [{ x: 70, y: 80, w: 60, h: 40 }]);
    const p = placed.get("AAA")!;
    expect(p.leader).not.toBeNull();
    expect(Math.hypot(p.x - 100, p.y - 100)).toBeGreaterThan(25);
    const near = placeLabels([{ iata: "AAA", x: 100, y: 100, r: 5 }], new Set(["AAA"]), { x: 0, y: 0, w: 400, h: 400 });
    expect(near.get("AAA")!.leader).toBeNull(); // with room, the label sits next to its airport
    const none = placeLabels([{ iata: "AAA", x: 5, y: 5, r: 4 }], new Set(["AAA"]), { x: 0, y: 0, w: 10, h: 10 });
    expect(none.size).toBe(0);
  });

  it("has a Northeast zoom inset with the corridor's airports", () => {
    const model = buildModel(NETWORK, DETAIL, params());
    const zoom = model.zoom!;
    expect(zoom.name).toBe("Northeast");
    expect(zoom.nodes.map((n) => n.iata).sort()).toEqual(["BOS", "BWI", "DCA", "EWR", "JFK", "LGA", "PHL"]);
    for (const n of zoom.nodes) expect(inNortheast(n.lat, n.lon)).toBe(true);
    expect(zoom.edges.every((e) => zoom.nodes.some((n) => n.iata === e.source) && zoom.nodes.some((n) => n.iata === e.target))).toBe(true);
  });
});

describe("the drawn model", () => {
  it("shows the 30 reporting airports and the edges among them with at least 10 rotation links by default", () => {
    const model = buildModel(NETWORK, DETAIL, params());
    expect(model.reportingSource).toBe("validation");
    expect(model.nodes.map((n) => n.iata).sort()).toEqual([...REPORTING].sort());
    expect(model.edges).toHaveLength(drawable(10, REPORTING));
    expect(model.edges).toHaveLength(102);
    expect(model.shownBeforeThreshold).toBe(drawable(1, REPORTING));
    expect(model.hiddenBelowThreshold).toBe(drawable(1, REPORTING) - drawable(10, REPORTING));
    expect(buildModel(NETWORK, DETAIL, params({ threshold: 1 })).edges).toHaveLength(770);
    const widths = [...model.edges].sort((a, b) => a.rotations - b.rotations).map((e) => e.width);
    expect(widths).toEqual([...widths].sort((a, b) => a - b));
  });

  it("shows every airport in the all-airports view and hides edges below that view's threshold", () => {
    const model = buildModel(NETWORK, DETAIL, params({ view: "all", threshold: 5 }));
    expect(model.nodes).toHaveLength(NETWORK.nodes.length);
    expect(model.edges.every((e) => e.rotations >= 5)).toBe(true);
    expect(model.edges).toHaveLength(drawable(5));
    expect(model.hiddenBelowThreshold).toBe(drawable(1) - drawable(5));
  });

  it("colours by D, M or R per scheduled departure from the baseline record", () => {
    const window = new Map(DETAIL.positions.included.airports_over_window.map((a) => [a.airport, a.excess_departure_delay_minutes_per_scheduled_departure]));
    for (const [colour, label, scale] of [["D", "attributed_data", SEQUENTIAL], ["M", "attributed_model", SEQUENTIAL], ["R", "residual", DIVERGING]] as const) {
      const model = buildModel(NETWORK, DETAIL, params({ colour }));
      for (const n of model.nodes) {
        expect(n.value).toEqual(window.get(n.iata)![colour]);
        expect(n.value.label).toBe(label);
        expect(n.fill).toBe(fillFor(window.get(n.iata)![colour].value, scale));
      }
    }
    const none = buildModel(NETWORK, null, params());
    expect(none.reportingSource).toBe("computed");
    expect(none.nodes.map((n) => n.iata).sort()).toEqual([...REPORTING].sort()); // same rule as the config
    expect(none.nodes.every((n) => n.value.value === null)).toBe(true);
  });

  it("uses a sequential scale with clearly separated lightness steps, dark to bright cyan, and no warning colours", () => {
    const steps = SEQUENTIAL.bins.map((b) => lightness(b.colour));
    for (let i = 1; i < steps.length; i++) expect(steps[i]! - steps[i - 1]!).toBeGreaterThanOrEqual(10);
    const hue = (hex: string) => {
      const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255) as [number, number, number];
      const max = Math.max(r, g, b);
      const d = max - Math.min(r, g, b);
      const h = max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
      return (h * 60 + 360) % 360;
    };
    for (const b of SEQUENTIAL.bins) {
      expect(hue(b.colour)).toBeGreaterThan(170); // cyan
      expect(hue(b.colour)).toBeLessThan(200);
    }
    for (const b of [...SEQUENTIAL.bins, ...DIVERGING.bins]) {
      const h = hue(b.colour);
      expect(h > 20 && h < 60).toBe(false); // amber stays a warning colour
      expect(h < 15 || h > 345).toBe(false); // so does red
    }
    expect(contrastRatio("#c3ccda", CANVAS_BG)).toBeGreaterThanOrEqual(3); // node outline against the canvas (WCAG 1.4.11)
  });

  it("uses a diverging scale for R, centred on 0", () => {
    expect(binOf(0, DIVERGING)).toBe(3);
    expect(DIVERGING.bins[3]).toMatchObject({ lo: -2, hi: 2 });
    const below = DIVERGING.bins.slice(0, 3).map((b) => [b.lo, b.hi] as const);
    const above = DIVERGING.bins.slice(4).map((b) => [b.lo, b.hi] as const);
    const mirror = (v: number | null) => (v === null ? null : -v);
    expect(above.map(([lo, hi]) => [mirror(hi), mirror(lo)]).reverse()).toEqual(below.map(([lo, hi]) => [lo, hi])); // symmetric
    const l = DIVERGING.bins.map((b) => lightness(b.colour));
    expect(l[3]).toBe(Math.max(...l)); // lightest at the centre, darker towards both ends
    expect(l[0]!).toBeLessThan(l[2]!);
    expect(l[6]!).toBeLessThan(l[4]!);
  });
});

describe("the network view", () => {
  it("draws the reporting airports as keyboard-reachable links with a full text name, and keeps every number labelled", async () => {
    await renderNetwork();
    const links = nodeLinks();
    expect(links).toHaveLength(30);
    const atl = links.find((a) => a.getAttribute("data-node") === "ATL")!;
    expect(atl.getAttribute("href")).toBe("/network?airport=ATL#details");
    expect(atl).not.toHaveAttribute("tabindex");
    expect(atl.getAttribute("aria-label")).toMatch(
      /^ATL: [\d,]+ scheduled departures \(observed\); D [\u2212\d.,]+ min \/ scheduled departure \(attributed \(data\)\); [\d,]+ position-unknown departures \(modelled\)$/,
    );
    expect(edgePaths()).toHaveLength(102);
    expect(edgePaths()[0]!.closest("a")).toHaveAttribute("tabindex", "-1");
    expect(document.querySelectorAll('[data-zoom-node]')).toHaveLength(7);
    expect(document.querySelector('[data-zoom-node]')).toHaveAttribute("tabindex", "-1");
    expect(unlabelledValues(document.body)).toEqual([]);
  });

  it("draws edges in slate, and the edges of the hovered or selected airport in orange", async () => {
    await renderNetwork({ airport: "DEN" });
    const lit = () => edgePaths().filter((p) => p.classList.contains("edge-active")).map((p) => p.getAttribute("data-edge")!);
    const den = lit();
    expect(den.length).toBeGreaterThan(0);
    expect(den.every((id) => id.includes("DEN"))).toBe(true);
    expect(edgePaths().filter((p) => !p.classList.contains("edge-active")).every((p) => !p.getAttribute("data-edge")!.includes("DEN"))).toBe(true);
    const ord = nodeLinks().find((a) => a.getAttribute("data-node") === "ORD")!;
    fireEvent.mouseEnter(ord);
    expect(lit().every((id) => id.includes("ORD"))).toBe(true);
    fireEvent.mouseLeave(ord);
    expect(lit()).toEqual(den); // back to the selected airport
  });

  it("shows the exact value and its label on hover and on keyboard focus", async () => {
    await renderNetwork();
    const atl = nodeLinks().find((a) => a.getAttribute("data-node") === "ATL")!;
    fireEvent.focus(atl);
    const card = document.querySelector<HTMLElement>('[data-hover-card="ATL"]')!;
    const window = DETAIL.positions.included.airports_over_window.find((a) => a.airport === "ATL")!;
    const d = window.excess_departure_delay_minutes_per_scheduled_departure.D.value!;
    expect(card).toHaveTextContent(`D: observed excess per scheduled departure ${d.toFixed(2).replace("-", "\u2212")} min / scheduled departure attributed (data)`);
    expect(within(card).getAllByText("observed")).toHaveLength(1);
    expect(within(card).getByText("modelled")).toBeInTheDocument();
    fireEvent.blur(atl);
    expect(document.querySelector('[data-hover-card="ATL"]')).toBeNull();
  });

  it("has a one-line legend header with the unit and chip, then a colour bar with bin edges", async () => {
    await renderNetwork();
    const legend = document.querySelector<HTMLElement>(".network-legend")!;
    const header = legend.querySelector(".legend-header")!;
    expect(header).toHaveTextContent("D: observed excess per scheduled departure, summary window (min / scheduled departure) attributed (data)");
    expect(legend.querySelectorAll(".chip")).toHaveLength(1); // the chip once, not per bin
    expect(legend.querySelectorAll(".colour-bar-step")).toHaveLength(SEQUENTIAL.bins.length);
    expect([...legend.querySelectorAll(".colour-bar-tick")].map((t) => t.textContent)).toEqual(["0", "15", "30", "60", "100"]);
    expect(legend.querySelector(".colour-bar")!.getAttribute("aria-label")).toContain("0, 15, 30, 60, 100");
    expect(screen.getByRole("link", { name: "Colour by M" })).toHaveAttribute("href", "/network?colour=M");
    expect(screen.getByRole("link", { name: "Colour by R (not reproduced)" })).toHaveAttribute("href", "/network?colour=R");
    expect(screen.getByRole("link", { name: "Colour by D" })).toHaveAttribute("aria-current", "true");
  });

  it("colours by R with its own diverging legend and the residual label", async () => {
    await renderNetwork({ colour: "R" });
    const legend = document.querySelector<HTMLElement>(".network-legend")!;
    expect(legend).toHaveAttribute("data-scale", "diverging");
    expect(legend.querySelector(".legend-header")).toHaveTextContent("R: observed excess not reproduced per scheduled departure");
    expect(within(legend).getByText("residual")).toBeInTheDocument();
    expect([...legend.querySelectorAll(".colour-bar-tick")].map((t) => t.textContent)).toEqual(["\u221230", "\u221210", "\u22122", "2", "10", "30"]);
    expect(legend).toHaveTextContent("centred on 0");
    expect(nodeLinks()[0]!.getAttribute("aria-label")).toContain("(residual)");
    expect(unlabelledValues(document.body)).toEqual([]);
  });

  it("offers the same data as text tables, each column labelled once in its header", async () => {
    await renderNetwork();
    const table = document.querySelector<HTMLElement>(".airports-table")!;
    const headers = [...table.querySelectorAll("thead [data-column-label]")].map((h) => h.getAttribute("data-column-label"));
    expect(headers).toEqual(["observed", "attributed_data", "attributed_model", "residual", "modelled", "observed"]);
    const atl = table.querySelector<HTMLElement>('tr[data-airport-row="ATL"]')!;
    expect(atl.querySelectorAll(".chip")).toHaveLength(0); // no chip per cell
    expect([...atl.querySelectorAll(".labelled")].map((l) => l.getAttribute("data-label"))).toEqual(headers);
    expect(within(atl).getByRole("link", { name: "ATL" })).toHaveAttribute("href", "/network?airport=ATL#details");
    expect(document.querySelectorAll("tr[data-edge-row]")).toHaveLength(0); // the edge table renders its rows only when opened
    fireEvent.click(screen.getByRole("button", { name: "Show the edges as a table" }));
    expect(document.querySelectorAll("tr[data-edge-row]")).toHaveLength(102);
    const edges = document.querySelector<HTMLElement>(".edges-table")!;
    expect([...edges.querySelectorAll("thead [data-column-label]")].map((h) => h.getAttribute("data-column-label"))).toEqual(["modelled", "observed"]);
    expect(edges.querySelectorAll("tbody .chip")).toHaveLength(0);
    expect(unlabelledValues(document.body)).toEqual([]);
  });

  it("shows the all-airports view with the threshold control, the insets and PBI placed", async () => {
    await renderNetwork({ view: "all" });
    expect(nodeLinks()).toHaveLength(NETWORK.nodes.length);
    expect(edgePaths()).toHaveLength(drawable(5));
    expect(screen.getByRole("spinbutton", { name: /Show edges with at least/ })).toHaveValue(5);
    expect(screen.getByRole("button", { name: "Show the airports as a table" })).toHaveAttribute("aria-expanded", "false");
    expect(document.body).not.toHaveTextContent("Not placed");
    expect(nodeLinks().some((a) => a.getAttribute("data-node") === "PBI")).toBe(true);
    for (const region of ["Alaska", "Hawaii", "Pacific (Guam, Saipan, American Samoa)", "Caribbean (Puerto Rico, US Virgin Islands)"]) {
      expect(document.querySelector(".network-canvas")).toHaveTextContent(region);
    }
  });

  it("has the threshold control in the reporting view too", async () => {
    await renderNetwork();
    expect(screen.getByRole("spinbutton", { name: /Show edges with at least/ })).toHaveValue(10);
    expect(document.body).toHaveTextContent("102 of 770 edges shown; default 10 in this view.");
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
    expect(within(within(panel).getByRole("status")).getByText("python -m eventweft.runs.regenerate").tagName).toBe("CODE");
    const rows = panel.querySelectorAll("tr[data-flight]");
    expect(rows).toHaveLength(Math.min(50, detail.departures.length));
    expect(rows[0]).toHaveTextContent("not available");
    expect(panel).toHaveTextContent("Departure capacity dependency");
    expect(detail.departures.filter((f) => f.position_unknown).length).toBe(detail.counts.position_unknown_departures.value);
    expect(unlabelledValues(panel)).toEqual([]);
  });

  it("shows simulated departures and delay components, labelled per column, and sorts", async () => {
    await renderNetwork({ airport: AIRPORT }, { [full.airport.url]: full.airport });
    const panel = document.querySelector<HTMLElement>(`[data-airport-panel="${AIRPORT}"]`)!;
    expect(within(panel).queryByRole("status")).not.toBeInTheDocument();
    const table = panel.querySelector<HTMLElement>(".flights-table")!;
    const columns = [...table.querySelectorAll("thead th")].map((th) => th.getAttribute("data-column-label"));
    expect(columns).toEqual([null, null, null, "observed", "modelled", "attributed_model", "attributed_model", "attributed_model", "attributed_model", null]);
    expect(table.querySelectorAll("tbody .chip")).toHaveLength(0);
    const first = table.querySelector<HTMLElement>("tr[data-flight]")!;
    expect([...first.querySelectorAll(".labelled")].map((l) => l.getAttribute("data-label"))).toEqual(["observed", "modelled", "attributed_model", "attributed_model", "attributed_model", "attributed_model"]);
    expect(unlabelledValues(panel)).toEqual([]);
    const header = within(panel).getByRole("button", { name: /^Simulated departure \(ground stop\), delay \(min\)/ });
    fireEvent.click(header);
    expect(header.closest("th")).toHaveAttribute("aria-sort", "ascending");
    fireEvent.click(header);
    expect(header.closest("th")).toHaveAttribute("aria-sort", "descending");
    const top = [...toRows((full.airport.body as AirportDetail).departures).rows].sort((a, b) => compareRows(a, b, "simulated", -1))[0]!;
    expect(panel.querySelector("tr[data-flight]")).toHaveAttribute("data-flight", top.id);
  });

  it("keeps undefined values last when sorting either way, and takes column labels from the API values", () => {
    const { rows, templates } = toRows((full.airport.body as AirportDetail).departures);
    const removed = rows.find((r) => !r.sim)!;
    const kept = rows.find((r) => r.sim)!;
    expect(compareRows(removed, kept, "simulated", 1)).toBeGreaterThan(0);
    expect(compareRows(removed, kept, "simulated", -1)).toBeGreaterThan(0);
    expect(templates).toEqual({
      observed: { label: "observed", unit: "minutes" },
      delay: { label: "modelled", unit: "minutes" },
      component: { label: "attributed_model", unit: "minutes" },
    });
  });
});

describe("the tail chain", () => {
  it("shows the rotation chain, observed against simulated, labelled per column", async () => {
    await renderNetwork({ airport: AIRPORT, tail: TAIL }, { [full.tail.url]: full.tail, [full.airport.url]: full.airport });
    const panel = document.querySelector<HTMLElement>(`[data-tail-panel="${TAIL}"]`)!;
    const chain = (full.tail.body as { chain: unknown[] }).chain;
    expect(panel.querySelectorAll("tr[data-chain-flight]")).toHaveLength(chain.length);
    const headers = [...panel.querySelectorAll("thead [data-column-label]")].map((h) => h.getAttribute("data-column-label"));
    expect(headers).toEqual(["observed", "modelled", "modelled", "attributed_model"]);
    expect(panel.querySelectorAll("tbody .chip")).toHaveLength(0);
    expect(unlabelledValues(panel)).toEqual([]);
    expect(panel).toHaveTextContent("observed times are BTS; simulated times are modelled");
  });

  it("shows the regenerate instruction when the run artifacts are absent", async () => {
    await renderNetwork({ airport: AIRPORT, tail: TAIL }, { [`/incidents/faa-notam-2023-01-11/network/tail/${TAIL}`]: json(404, artifactsMissing.body) });
    const section = screen.getByRole("region", { name: `Aircraft ${TAIL}` });
    expect(within(section).getByRole("status")).toHaveTextContent("run artifacts not present");
    expect(within(section).getByText("python -m eventweft.runs.regenerate").tagName).toBe("CODE");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("the edge inspector", () => {
  it("shows the edge's type, parameters, classification and evidence, each value with its own chip", async () => {
    const edge = buildModel(NETWORK, DETAIL, params()).edges.at(-1)!; // the most rotation links
    await renderNetwork({ edge: edge.id });
    const inspector = document.querySelector<HTMLElement>(`[data-inspector="${edge.id}"]`)!;
    expect(inspector).toHaveTextContent(`Edge ${edge.source} to ${edge.target}`);
    expect(inspector).toHaveTextContent("aircraft flow");
    expect(inspector).toHaveTextContent("reported");
    const values = [...inspector.querySelectorAll(".labelled")];
    expect(values.map((v) => v.getAttribute("data-label"))).toEqual(["observed", "modelled"]);
    expect(values.every((v) => v.querySelector(".chip"))).toBe(true); // a single-value display keeps per-value chips
    expect(values[1]).toHaveTextContent(String(edge.rotations));
    expect(inspector).toHaveTextContent("BTS Reporting Carrier On-Time Performance, normalized, 2023-01-11");
    expect(document.querySelector(`path[data-edge="${edge.id}"]`)).toHaveClass("edge-selected");
  });
});
