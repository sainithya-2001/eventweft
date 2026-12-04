/**
 * The Overview hero, from the recorded API responses. Its numbers must equal the validation record and the incident,
 * every number must carry its label, the text must not use causal words, and nothing may force the page wider than a
 * 360 px screen. jsdom does no layout, so overflow is checked structurally here (no fixed widths, the figure drawn at its
 * measured width with every label inside it, every table in a scroll container); a real browser check at 360, 1024 and
 * 1920 px is part of the release check.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { OverviewView } from "@/components/OverviewView";
import { SHARE_UNIT } from "@/lib/format";
import { heroOf, orderSources } from "@/lib/hero";
import { loadOverview } from "@/lib/overview";
import type { Claim, Incident, Source, TimelineEvent, ValidationList } from "@/lib/types";
import type { Detail } from "@/lib/validation";

import { unlabelledValues } from "./label-rules";
import { BASE, fresh, recordedFetcher } from "./recorded";

const INCIDENT = fresh.incident.body as Incident;
const CLAIMS = fresh.claims.body as Claim[];
const TIMELINE = fresh.timeline.body as TimelineEvent[];
const SOURCES = fresh.sources.body as Source[];
const LIST = fresh.validation.body as ValidationList;
const BASELINE = LIST.records.find((r) => r.variant === "baseline")!;
const DETAIL = fresh.validationDetail.body as Detail;
const ms = (iso: string) => new Date(iso).getTime();

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function widthIs(px: number): void {
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    const width = this.classList.contains("strands") ? px : 0;
    return { width, height: 0, x: 0, y: 0, top: 0, left: 0, right: width, bottom: 0, toJSON: () => ({}) } as DOMRect;
  });
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} unobserve() {} });
}

async function renderOverview() {
  const data = await loadOverview(recordedFetcher(), BASE);
  render(<OverviewView data={data} />);
  return screen.getByTestId("hero");
}

describe("hero numbers", () => {
  const hero = heroOf(INCIDENT, CLAIMS, TIMELINE, BASELINE, DETAIL)!;
  const totals = BASELINE.positions.included.headline.total_excess_departure_delay_minutes;

  it("match the validation record and the incident", () => {
    expect(hero.share).toEqual({ value: totals.M.value! / totals.D.value!, label: "m_over_d", unit: SHARE_UNIT });
    expect(hero.D).toEqual(totals.D);
    expect(hero.D.label).toBe("attributed_data");
    const sel = INCIDENT.ground_stop.selected;
    expect([hero.start, hero.end]).toEqual([sel.start_utc, sel.end_utc]);
    expect(hero.duration.minutes).toBe((ms(sel.end_utc!) - ms(sel.start_utc!)) / 60_000);
    // the two candidates' end readings, straight from the incident
    const ends = INCIDENT.ground_stop.candidates.map((c) => ms(c.end!.model_reading_utc));
    expect(hero.gap).toEqual({ value: (Math.max(...ends) - Math.min(...ends)) / 60_000, label: "modelled", unit: "minutes" });
    expect(hero.controlDays.count).toBe(DETAIL.control_days.used.length);
  });

  it("draws the figure from the hourly series, the timeline and the candidates", () => {
    const f = hero.figure!;
    expect(f.hours.map((h) => h.hour)).toEqual(DETAIL.positions.included.hourly_network.map((h) => h.hour_utc));
    for (const h of f.hours) {
      const row = DETAIL.positions.included.hourly_network.find((r) => r.hour_utc === h.hour)!.total_excess_departure_delay_minutes;
      expect([h.D, h.M, h.R]).toEqual([row.D, row.M, row.R]);
    }
    expect(f.band).toEqual({ start: INCIDENT.ground_stop.selected.start_utc, end: INCIDENT.ground_stop.selected.end_utc });
    expect([...f.events, ...f.outside].map((e) => e.claimId).sort()).toEqual(TIMELINE.map((e) => e.claim_id).sort());
    const readings = new Set(INCIDENT.ground_stop.candidates.flatMap((c) => [c.start?.model_reading_utc, c.end?.model_reading_utc]));
    expect(f.stitches.length).toBeGreaterThan(0);
    for (const s of f.stitches) {
      expect(readings.has(s.time)).toBe(true);
      expect(s.claimIds).toEqual(TIMELINE.filter((e) => e.time_utc === s.time).map((e) => e.claim_id));
    }
    expect(f.conflict?.times).toEqual(INCIDENT.ground_stop.candidates.map((c) => c.end!.model_reading_utc).sort());
  });
});

describe("the hero on the page", () => {
  it("sits above everything already on the Overview", async () => {
    const hero = await renderOverview();
    const overview = hero.closest(".overview")!;
    expect(overview.firstElementChild).toBe(hero);
    // heading order: the hero headline is the page's only h1, and the incident title follows it as an h2
    const h1s = screen.getAllByRole("heading", { level: 1 });
    expect(h1s).toHaveLength(1);
    expect(hero.contains(h1s[0]!)).toBe(true);
    expect(h1s[0]).toHaveTextContent("January 11, 2023: the FAA stopped every domestic departure.");
    const title = overview.querySelector("h2.incident-title")!;
    expect(title).toHaveTextContent("FAA NOTAM outage and nationwide ground stop, January 11, 2023");
    expect(h1s[0]!.compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // no label chip inside any heading of the hero
    expect(hero.querySelectorAll("h1 .chip, h2 .chip, h3 .chip")).toHaveLength(0);
  });

  it("states the duration from the selected times, and the three findings with their chips", async () => {
    const hero = await renderOverview();
    expect(hero.querySelector(".hero-sub")).toHaveTextContent("For 1 h 52 min modelled, from 12:15Z");
    expect(hero.querySelector(".hero-sub")).toHaveTextContent("to 14:07Z");
    const card = (k: string) => hero.querySelector<HTMLElement>(`[data-card="${k}"]`)!;
    const totals = BASELINE.positions.included.headline.total_excess_departure_delay_minutes;
    expect(card("share")).toHaveTextContent(`${Math.round((totals.M.value! / totals.D.value!) * 100)}%`);
    expect(card("share")).toHaveTextContent("of the extra delay reproduced by the model");
    expect(card("D")).toHaveTextContent(`${Math.round(totals.D.value!).toLocaleString("en-US")} min`);
    expect(card("D")).toHaveTextContent("extra delay compared with four normal Wednesdays");
    expect(card("gap")).toHaveTextContent("17 min");
    expect(card("gap").querySelectorAll("p")[1]).toHaveTextContent(/^between the two official end times, both run as model inputs$/);
    expect(within(card("gap")).getByRole("link", { name: "two official end times" })).toHaveAttribute("href", "/evidence#candidates-title");
    expect([..."share D gap".split(" ")].map((k) => card(k).querySelector(".chip")?.getAttribute("data-label"))).toEqual(["m_over_d", "attributed_data", "modelled"]);
    expect(hero).toHaveTextContent("For incident investigators, aviation analysts and journalists who need every number traced to a source.");
    expect(within(hero).getByRole("link", { name: "Follow one flight through the day" })).toHaveAttribute("href", "/network?airport=ATL#details");
    expect(within(hero).getByRole("link", { name: "What if the response had been different?" })).toHaveAttribute("href", "/validation#what-if");
    expect(within(hero).getByRole("link", { name: "See every source" })).toHaveAttribute("href", "/evidence");
    expect(within(hero).getAllByRole("link").filter((l) => l.closest(".hero-links")).map((l) => l.textContent)).toEqual(["Follow one flight through the day", "What if the response had been different?", "See every source"]);
  });

  it("gives every number a label: a labelled value with its chip, a labelled column, or a time", async () => {
    const hero = await renderOverview();
    expect(unlabelledValues(hero)).toEqual([]);
    const walker = document.createTreeWalker(hero, NodeFilter.SHOW_TEXT);
    const bare: string[] = [];
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const el = n.parentElement!;
      if (!/\d/.test(n.textContent ?? "") || el.closest("svg")) continue; // the SVG draws only axis times; its values are in the tables
      if (el.closest(".labelled") || el.closest("time")) continue;
      if (el.closest("a") && /^C\d+$/.test((n.textContent ?? "").trim())) continue; // claim ids are names, not numbers
      if (el.closest(".event-title")) continue; // a claim's own wording, shown with its claim link
      bare.push((n.textContent ?? "").trim());
    }
    expect(bare).toEqual([]);
  });

  it("uses no causal words", async () => {
    const hero = await renderOverview();
    const text = [hero.textContent ?? "", hero.querySelector("svg")?.getAttribute("aria-label") ?? ""].join(" ");
    expect(text).not.toMatch(/\b(caus\w*|because|due to|led to|lead to|resulted in|results? from|blam\w*|responsible for|triggered)\b/i);
    expect(text).toMatch(/reproduced/);
  });

  it("links each evidence dot to its claim, stitches the order and lift claims, and notes the conflict", async () => {
    const hero = await renderOverview();
    const svg = hero.querySelector("svg.strands-canvas")!;
    expect([...svg.querySelectorAll("[data-lane]")].map((l) => l.getAttribute("data-lane"))).toEqual(["Evidence", "Flight data", "Model", "Error"]);
    for (const a of svg.querySelectorAll("a[data-claim]")) expect(a.getAttribute("href")).toBe(`/evidence#claim-${a.getAttribute("data-claim")}`);
    expect(svg.querySelectorAll("a[data-claim]").length).toBeGreaterThan(0);
    expect([...svg.querySelectorAll("[data-stitch]")].map((s) => s.getAttribute("data-stitch"))).toEqual(["2023-01-11T12:15:00Z", "2023-01-11T13:50:00Z", "2023-01-11T14:07:00Z"]);
    expect(hero.querySelector('[data-conflict="end"]')).toHaveTextContent("The sources disagree on the end: 13:50Z vs 14:07Z (C02, C04). The model uses 14:07Z.");
    expect(svg.getAttribute("aria-label")).toMatch(/^The day on one UTC axis/);
    expect(svg.getAttribute("aria-label")).toContain("Hours before the summary window opens at 12:00Z are hatched: they are outside the model.");
    expect(hero.querySelector("details summary")).toHaveTextContent("The figure as tables");
    expect(hero.querySelectorAll("table.strands-hours tbody tr")).toHaveLength(DETAIL.positions.included.hourly_network.length);
  });
});

describe("the hours before the summary window", () => {
  it("are shaded across all four lanes, from the axis start to the window start, and named in the legend", async () => {
    widthIs(1024);
    const hero = await renderOverview();
    const svg = hero.querySelector<SVGSVGElement>("svg.strands-canvas")!;
    const shade = svg.querySelector<SVGRectElement>('rect[data-region="before-window"]')!;
    expect(shade).not.toBeNull();
    expect(shade.getAttribute("fill")).toBe("url(#strands-outside-model)");
    expect(svg.querySelector("pattern#strands-outside-model")).not.toBeNull();
    // the same axis as the figure: 116 px for the lane names and 8 px on the right at this width
    const f = heroOf(INCIDENT, CLAIMS, TIMELINE, BASELINE, DETAIL)!.figure!;
    const plotW = 1024 - 116 - 8;
    const at = (iso: string) => 116 + ((ms(iso) - f.t0) / (f.t1 - f.t0)) * plotW;
    expect(Number(shade.getAttribute("x"))).toBe(116);
    expect(Number(shade.getAttribute("x")) + Number(shade.getAttribute("width"))).toBeCloseTo(at(DETAIL.summary_window_utc.start), 6);
    expect(f.windowStart).toBe(DETAIL.summary_window_utc.start);
    // it spans all four lanes, like the ground-stop band
    const band = svg.querySelector<SVGRectElement>("rect.strands-band")!;
    expect([shade.getAttribute("y"), shade.getAttribute("height")]).toEqual([band.getAttribute("y"), band.getAttribute("height")]);
    expect(hero.querySelector('[data-legend="before-window"]')).toHaveTextContent("Before the summary window (12:00Z): outside the model");
  });
});

describe("no horizontal overflow at 360, 1024 and 1920 px", () => {
  for (const px of [360, 1024, 1920]) {
    it(`draws the figure at its measured width, ${px} px, with every label inside it`, async () => {
      widthIs(px);
      const hero = await renderOverview();
      const svg = hero.querySelector<SVGSVGElement>("svg.strands-canvas")!;
      expect(svg.getAttribute("data-width")).toBe(String(px));
      expect(svg.getAttribute("viewBox")).toMatch(new RegExp(`^0 0 ${px} \\d+$`));
      expect(svg.getAttribute("width")).toBeNull();
      expect(svg.style.minWidth).toBe("");
      const ticks = [...svg.querySelectorAll<SVGTextElement>("text.strands-tick")].map((t) => Number(t.getAttribute("x")));
      expect(ticks.length).toBeGreaterThan(1);
      // ticks are centred: about 3 characters of 12 px text, so 12 px each side must fit, and neighbours must not touch
      for (const x of ticks) expect(x - 12 >= 0 && x + 12 <= px).toBe(true);
      for (let i = 1; i < ticks.length; i++) expect(ticks[i]! - ticks[i - 1]!).toBeGreaterThanOrEqual(30);
      for (const t of svg.querySelectorAll<SVGTextElement>("text.strands-lane-name")) expect(Number(t.getAttribute("x"))).toBeLessThanOrEqual(px);
    });
  }

  it("keeps every table on the Overview in a scroll container and sets no fixed pixel widths", async () => {
    const hero = await renderOverview();
    const overview = hero.closest(".overview")!;
    const tables = [...overview.querySelectorAll("table")];
    expect(tables.length).toBeGreaterThan(2);
    for (const t of tables) expect(t.closest(".table-scroll"), t.className).not.toBeNull();
    const css = readFileSync(join(__dirname, "..", "app", "globals.css"), "utf-8");
    expect(css).not.toMatch(/repeat\(auto-fit,\s*minmax\(\d+px/); // every auto-fit grid can shrink below its minimum
    const rules = [...css.matchAll(/([^{}]+)\{([^}]*)\}/g)].filter(([, sel]) => /hero|strands/.test(sel!));
    expect(rules.length).toBeGreaterThan(5);
    // no fixed width wider than a legend swatch (2 rem or 32 px)
    for (const [, sel, body] of rules) {
      for (const m of body!.matchAll(/(?:^|[\s;])(?:min-)?width:\s*(\d+(?:\.\d+)?)(px|rem|em)/g)) {
        const px = Number(m[1]) * (m[2] === "px" ? 1 : 16);
        expect(px, `${sel!.trim()}: ${m[0].trim()}`).toBeLessThanOrEqual(32);
      }
    }
  });
});

describe("key sources", () => {
  it("lists primary sources first, then secondary, each by date", async () => {
    const expected = [...SOURCES].sort((a, b) =>
      (a.source_type === "primary" ? 0 : 1) - (b.source_type === "primary" ? 0 : 1) || (a.published_on ?? "").localeCompare(b.published_on ?? ""),
    ); // fmt: skip
    expect(orderSources(SOURCES).map((s) => s.id)).toEqual(expected.map((s) => s.id));
    await renderOverview();
    const shown = [...document.querySelectorAll<HTMLElement>("ul.sources li[data-source]")].map((li) => li.getAttribute("data-source"));
    expect(shown).toEqual(expected.map((s) => s.id));
    const types = shown.map((id) => SOURCES.find((s) => s.id === id)!.source_type);
    expect(types.indexOf("secondary")).toBeGreaterThan(types.lastIndexOf("primary"));
  });
});
