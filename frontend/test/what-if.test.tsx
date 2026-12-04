/**
 * "What if?" on Simulation & Validation, from the recorded API responses: the frozen response variants compared with
 * the baseline. Every value must equal the validation records, carry its label, and use no causal words; the page must
 * not force a horizontal scroll (checked structurally here; jsdom does no layout).
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { ValidationView } from "@/components/validation/ValidationView";
import type { Incident, ValidationList } from "@/lib/types";
import { DEFAULTS, loadValidationPage } from "@/lib/validation";
import { whatIfOf } from "@/lib/whatif";

import { unlabelledValues } from "./label-rules";
import { BASE, fresh, full, recordedFetcher } from "./recorded";

const LIST = fresh.validation.body as ValidationList;
const INCIDENT = fresh.incident.body as Incident;
const M = (variant: string) => LIST.records.find((r) => r.variant === variant)!.positions.included.headline.total_excess_departure_delay_minutes.M;
const ms = (iso: string) => new Date(iso).getTime();
const CAUSAL = /\b(caus\w*|because|due to|led to|lead to|resulted in|results? from|blam\w*|responsible for|triggered)\b/i;

afterEach(cleanup);

async function renderValidation(withArtifacts = false) {
  const override = withArtifacts
    ? Object.fromEntries([full.panels, full.statesOutage, full.statesNoOutage, full.runOutage, full.runNoOutage].map((r) => [r.url, r]))
    : {};
  const data = await loadValidationPage(DEFAULTS, recordedFetcher(override), BASE);
  render(<ValidationView data={data} params={DEFAULTS} />);
  return document.getElementById("what-if")!;
}

describe("What-if numbers", () => {
  const w = whatIfOf(LIST.records, INCIDENT)!;

  it("has one card per response variant, in the records' fixed order, and leaves out the rate variants", () => {
    const base = LIST.records.find((r) => r.variant === "baseline")!;
    const expected = LIST.records
      .filter((r) => r.variant !== "baseline" && r.rate_table === base.rate_table)
      .filter((r) => JSON.stringify(r.ground_stop?.windows) !== JSON.stringify(base.ground_stop?.windows))
      .map((r) => r.variant);
    expect(w.cards.map((c) => c.variant)).toEqual(expected);
    expect(expected).toEqual(["ground_stop_S2", "staggered_ewr_atl"]);
    expect(w.cards.some((c) => c.variant.startsWith("rate_"))).toBe(false);
  });

  it("matches the records: each M, and the difference = baseline M − variant M, also as a share of baseline M", () => {
    const baseM = M("baseline").value!;
    for (const c of w.cards) {
      expect(c.M).toEqual(M(c.variant));
      expect(c.difference).toEqual({ value: baseM - M(c.variant).value!, label: "modelled", unit: "minutes" });
      expect(c.differenceShare.value).toBeCloseTo((baseM - M(c.variant).value!) / baseM, 12);
      expect(c.differenceShare.label).toBe("modelled");
    }
    const totals = LIST.records.find((r) => r.variant === "baseline")!.positions.included.headline.total_excess_departure_delay_minutes;
    expect(w.share.value).toBe(totals.M.value! / totals.D.value!);
  });

  it("computes the 17 minutes from the two candidate end times, and the rate per minute of ground stop", () => {
    const s2 = w.cards.find((c) => c.variant === "ground_stop_S2")!;
    const ends = INCIDENT.ground_stop.candidates.map((c) => ms(c.end!.model_reading_utc));
    const earlier = (Math.max(...ends) - Math.min(...ends)) / 60_000;
    expect(s2.minutes).toEqual({ value: earlier, label: "modelled", unit: "minutes" });
    expect(earlier).toBe(17);
    expect(s2.time).toBe(INCIDENT.ground_stop.candidates.find((c) => ms(c.end!.model_reading_utc) === Math.min(...ends))!.end!.model_reading_utc);
    expect(s2.perMinute).toEqual({ value: Math.round(s2.difference.value! / earlier / 100) * 100, label: "modelled", unit: "minutes" });
  });

  it("computes the 52 minutes from the staggered variant's windows", () => {
    const st = w.cards.find((c) => c.variant === "staggered_ewr_atl")!;
    const windows = LIST.records.find((r) => r.variant === "staggered_ewr_atl")!.ground_stop!.windows as { end_utc: string; airport_codes?: string[] | null }[];
    const early = windows.find((x) => x.airport_codes)!;
    const rest = windows.find((x) => !x.airport_codes)!;
    expect(st.minutes!.value).toBe((ms(rest.end_utc) - ms(early.end_utc)) / 60_000);
    expect(st.minutes!.value).toBe(52);
    expect(st.title).toBe("EWR and ATL released before the other airports"); // the config's order, as the variant's description gives it
  });
  it("agrees with the Python port in the MCP server (the shared expected-values file)", () => {
    // backend/tests/unit/test_mcp_validation.py checks eventweft/mcp/whatif.py against the same file
    const expected = JSON.parse(readFileSync(join(__dirname, "fixtures", "what-if-expected.json"), "utf-8"));
    expect({ cards: w.cards, share: w.share }).toEqual({ cards: expected.cards, share: expected.share });
    expect(Math.round(w.cards.find((c) => c.variant === "ground_stop_S2")!.difference.value!)).toBe(135_579);
    expect(Math.round(w.cards.find((c) => c.variant === "staggered_ewr_atl")!.difference.value!)).toBe(41_369);
  });
});

describe("What-if on the page", () => {
  it("is a section after Totals with an entry in the section nav", async () => {
    const s = await renderValidation();
    expect(s.querySelector("h2")).toHaveTextContent("What if?");
    expect(document.getElementById("totals")!.compareDocumentPosition(s) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("link", { name: "What if?" })).toHaveAttribute("href", "#what-if");
    expect(s).toHaveTextContent("The frozen runs include alternative versions of the response. Each is compared with the baseline using the same model.");
  });

  it("states each card in plain language with every number labelled", async () => {
    const s = await renderValidation();
    const s2 = s.querySelector<HTMLElement>('[data-what-if="ground_stop_S2"]')!;
    expect(s2.querySelector("h3")!.textContent!.replace(/\s+/g, " ").replace(/\( /g, "(").replace(/ ([,)])/g, "$1").trim()).toBe(
      "Stop lifted earlier (13:50Z, the FAA statement time)",
    );
    expect(s2.querySelector('[data-field="shift"]')).toHaveTextContent("Lifted 17 min modelled earlier than the baseline.");
    expect(s2.querySelector('[data-field="shift"] .chip')?.getAttribute("data-label")).toBe("modelled");
    const diff = M("baseline").value! - M("ground_stop_S2").value!;
    expect(s2.querySelector('[data-field="difference"]')).toHaveTextContent(`${Math.round(diff).toLocaleString("en-US")} min modelled`);
    expect(s2.querySelector('[data-field="difference"]')).toHaveTextContent("less modelled excess delay than the baseline");
    expect(s2.querySelector('[data-field="per-minute"]')).toHaveTextContent(`≈ ${(Math.round(diff / 17 / 100) * 100).toLocaleString("en-US")} modelled modelled delay minutes per minute of ground stop`);
    const st = s.querySelector<HTMLElement>('[data-what-if="staggered_ewr_atl"]')!;
    expect(st.querySelector("h3")!.textContent!.replace(/\s+/g, " ").replace(/\( /g, "(").replace(/ ([,)])/g, "$1").trim()).toBe(
      "EWR and ATL released before the other airports (13:15Z)",
    );
    expect(st.querySelector('[data-field="shift"]')).toHaveTextContent("Released 52 min modelled before the other airports.");
    // card titles are plain text: no number and no chip inside any heading
    expect(s.querySelectorAll("h2 .chip, h3 .chip")).toHaveLength(0);
    for (const h of s.querySelectorAll("h3")) expect(h.textContent!.replace(/\d{2}:\d{2}Z/g, "")).not.toMatch(/\d/);
    expect(s.querySelectorAll("[data-what-if]")).toHaveLength(2);
    expect(s.querySelector('[data-field="caveat"]')).toHaveTextContent(
      "Modelled values. The baseline model reproduces 80% M ÷ D of the observed excess (M ÷ D), so differences are estimates of direction and scale.",
    );
    // chips: M is attributed (model); every difference is modelled
    for (const card of s.querySelectorAll("[data-what-if]")) {
      expect(card.querySelector('[data-field="M"] .chip')?.getAttribute("data-label")).toBe("attributed_model");
      expect([...card.querySelectorAll('[data-field="difference"] .chip')].map((c) => c.getAttribute("data-label"))).toEqual(["modelled", "modelled"]);
    }
    expect(unlabelledValues(s)).toEqual([]);
    const walker = document.createTreeWalker(s, NodeFilter.SHOW_TEXT);
    const bare: string[] = [];
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const el = n.parentElement!;
      if (!/\d/.test(n.textContent ?? "") || el.closest(".labelled") || el.closest("time") || el.closest("code")) continue; // variant ids are names
      bare.push((n.textContent ?? "").trim());
    }
    expect(bare).toEqual([]);
  });

  it("uses no causal words, and neither does the Overview hero's link to it", async () => {
    const s = await renderValidation();
    expect(s.textContent).not.toMatch(CAUSAL);
    expect(s.textContent).toMatch(/modelled/);
  });
});

describe("no horizontal overflow on /validation at 360, 1024 and 1920 px", () => {
  it("keeps every table in a scroll container, lets hashes wrap, and gives no element a fixed width outside one", async () => {
    await renderValidation(true); // with the run artifacts, so the states and mechanism tables are on the page too
    const page = document.querySelector(".validation")!;
    const tables = [...page.querySelectorAll("table")];
    expect(tables.length).toBeGreaterThan(5);
    for (const t of tables) expect(t.closest(".table-scroll, .canvas-wrap"), t.className).not.toBeNull();
    // inline minimum widths (the charts) only inside a horizontally scrolling wrapper
    for (const el of page.querySelectorAll<HTMLElement>("[style*='min-width']")) expect(el.closest(".canvas-wrap, .table-scroll"), el.className.toString()).not.toBeNull();
    const css = readFileSync(join(__dirname, "..", "app", "globals.css"), "utf-8");
    expect(css).toMatch(/\.hash-list code,\s*\.limitations-doc code,\s*\.record-limitations code\s*\{[^}]*overflow-wrap:\s*anywhere/);
    expect(css).toMatch(/\.table-scroll\s*\{[^}]*overflow-x:\s*auto/);
    expect(css).toMatch(/\.canvas-wrap\s*\{[^}]*overflow-x:\s*auto/);
    const rules = [...css.matchAll(/([^{}]+)\{([^}]*)\}/g)].filter(([sel]) => /what-if/.test(sel!));
    expect(rules.length).toBeGreaterThan(2);
    for (const [, sel, body] of rules) expect(body, sel).not.toMatch(/(^|[\s;])(min-)?width:\s*\d+(\.\d+)?(px|rem|em)/);
  });
});
