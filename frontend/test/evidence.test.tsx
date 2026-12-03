/** Evidence & Timeline rendered from the recorded API responses (test/fixtures/api). */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { EvidenceView } from "@/components/EvidenceView";
import { claimsBehind, conflictPartners, filterClaims, findConflicts, isSelected, loadEvidence, quotedPart } from "@/lib/evidence";
import type { Claim, Incident } from "@/lib/types";

import artifactsMissing from "./fixtures/api/artifacts_missing.json";
import claimsFixture from "./fixtures/api/claims.json";
import incidentFixture from "./fixtures/api/incident.json";
import { unlabelledValues } from "./label-rules";
import { BASE, json, recordedFetcher } from "./recorded";

const CLAIMS = claimsFixture.body as Claim[];
const INCIDENT = incidentFixture.body as Incident;

async function renderEvidence(override: Record<string, Response> = {}) {
  const data = await loadEvidence(recordedFetcher(override), BASE);
  render(<EvidenceView data={data} />);
  return data;
}

const claimCard = (id: string) => document.querySelector<HTMLElement>(`li[data-claim="${id}"]`);
const shownClaims = () => [...document.querySelectorAll<HTMLElement>("li[data-claim]")].map((el) => el.getAttribute("data-claim"));

describe("claims", () => {
  it("shows every claim with its classification, confidence, review status, excerpt, locator and source link", async () => {
    await renderEvidence();
    expect(shownClaims()).toEqual(CLAIMS.map((c) => c.id));
    for (const claim of CLAIMS) {
      const card = claimCard(claim.id)!;
      expect(card).toHaveTextContent(claim.text);
      expect(card.querySelector('[data-field="classification"]')).toHaveTextContent(claim.classification);
      expect(card.querySelector('[data-field="confidence"]')).toHaveTextContent(`confidence ${claim.confidence}`);
      expect(card.querySelector('[data-field="status"]')).toHaveTextContent(`review: ${claim.status}`);
      for (const s of claim.sources ?? []) {
        if (s.excerpt) expect(within(card).getByText(s.excerpt).tagName).toBe("BLOCKQUOTE");
        expect(card).toHaveTextContent(`Locator: ${s.locator}`);
        const link = within(card).getAllByRole("link", { name: s.title })[0]!;
        expect(link).toHaveAttribute("href", s.url);
        expect(link).toHaveAttribute("rel", "noopener noreferrer");
        expect(link).toHaveAttribute("target", "_blank");
      }
    }
    expect(claimCard("C02")).toHaveTextContent("Uncertainty: Stated to the minute");
    expect(unlabelledValues(document.body)).toEqual([]);
    expect(claimCard("C08")).toHaveTextContent("no time stated");
  });

  it("filters by source type", async () => {
    await renderEvidence();
    const filters = screen.getByRole("group", { name: "Filter claims" });
    fireEvent.click(within(filters).getByRole("checkbox", { name: "secondary" }));
    expect(shownClaims()).toEqual(["C01", "C02", "C03", "C04", "C05", "C06"]); // the claims with a primary source
    expect(screen.getByText("Showing the claims that match the filters.")).toBeInTheDocument();
    fireEvent.click(within(filters).getByRole("checkbox", { name: "secondary" }));
    fireEvent.click(within(filters).getByRole("checkbox", { name: "primary" }));
    expect(shownClaims()).toEqual(["C07", "C08", "C09", "C10", "C11", "C12"]);
    fireEvent.click(within(filters).getByRole("checkbox", { name: "primary" }));
    expect(shownClaims()).toHaveLength(CLAIMS.length);
    expect(screen.getByText("Showing every claim.")).toBeInTheDocument();
  });

  it("filters by classification, and says so when nothing matches", async () => {
    await renderEvidence();
    const filters = screen.getByRole("group", { name: "Filter claims" });
    const boxes = within(within(filters).getByRole("group", { name: "Classification" })).getAllByRole("checkbox");
    expect(boxes.map((b) => b.parentElement!.textContent)).toEqual(["reported"]); // the seed holds reported claims only
    fireEvent.click(boxes[0]!);
    expect(shownClaims()).toEqual([]);
    expect(screen.getByText("No claims match these filters.")).toBeInTheDocument();
  });

  it("applies both filters together", () => {
    const mixed: Claim[] = [
      { ...CLAIMS[0]!, id: "A", classification: "inferred" },
      { ...CLAIMS[6]!, id: "B", classification: "reported" },
      { ...CLAIMS[0]!, id: "C", classification: "reported" },
    ];
    expect(filterClaims(mixed, new Set(["reported"]), new Set(["primary"])).map((c) => c.id)).toEqual(["C"]);
    expect(filterClaims(mixed, new Set(["inferred", "reported"]), new Set(["secondary"])).map((c) => c.id)).toEqual(["B"]);
  });
});

describe("the ground-stop candidates", () => {
  it("shows both candidates side by side with wording, precision, the approximation note and the reading", async () => {
    await renderEvidence();
    const cards = [...document.querySelectorAll<HTMLElement>("[data-candidate]")].filter((el) => el.tagName === "ARTICLE");
    expect(cards.map((c) => c.getAttribute("data-candidate"))).toEqual(["S1 Nolen testimony", "S2 FAA statements"]);
    const [s1, s2] = cards as [HTMLElement, HTMLElement];
    const end1 = s1.querySelector<HTMLElement>('[data-boundary="end"]')!;
    expect(end1).toHaveTextContent("at 9:07 a.m. EST");
    expect(end1.querySelector('[data-field="precision"]')).toHaveTextContent("exact minute");
    expect(end1).toHaveTextContent("stated to the minute");
    expect(end1.querySelector("time")).toHaveTextContent("2023-01-11 14:07Z");
    const start2 = s2.querySelector<HTMLElement>('[data-boundary="start"]')!;
    expect(start2).toHaveTextContent('"The FAA has ordered airlines to pause all domestic departures"');
    expect(start2.querySelector('[data-field="precision"]')).toHaveTextContent("approximate");
    expect(start2).toHaveTextContent("upper bound: the order was in place by the time of this statement");
    expect(within(end1).getByRole("link", { name: "C02" })).toHaveAttribute("href", "#claim-C02");
    expect(start2.querySelector(".wording")!.tagName).toBe("SPAN"); // it carries its own quotes, so none are added
    expect(end1.querySelector(".wording")!.tagName).toBe("Q"); // "at 9:07 a.m. EST" has none, so it is quoted
  });

  it("never doubles the quotation marks of a wording that has its own", async () => {
    await renderEvidence();
    const text = document.body.textContent!;
    expect(text).not.toContain("departures\"\"");
    expect(text).not.toContain("lifted.\"\"");
    for (const q of document.querySelectorAll("q.wording")) expect(q.textContent).not.toMatch(/["\u201c\u201d]/);
  });

  it("marks which candidate is selected and why", async () => {
    await renderEvidence();
    const s1 = document.querySelector<HTMLElement>('article[data-candidate="S1 Nolen testimony"]')!;
    const s2 = document.querySelector<HTMLElement>('article[data-candidate="S2 FAA statements"]')!;
    expect(s1.querySelector('[data-field="status"]')).toHaveTextContent("selected for the baseline");
    expect(s1.querySelector('[data-field="status"]')).toHaveTextContent("assumed");
    expect(s1).toHaveTextContent("Why: Only source giving both order and lift times; S2 gives statement publication times, which are upper bounds.");
    expect(s2.querySelector('[data-field="status"]')).toHaveTextContent("not selected for the baseline");
    expect(isSelected(INCIDENT, "S1 Nolen testimony")).toBe(true);
    expect(isSelected(INCIDENT, "S2 FAA statements")).toBe(false);
  });

  it("says plainly when a candidate gives no time for a boundary", async () => {
    const one = structuredClone(INCIDENT);
    one.ground_stop.candidates[1]!.end = null;
    await renderEvidence({ "/incidents/faa-notam-2023-01-11": json(200, one) });
    const s2 = document.querySelector<HTMLElement>('article[data-candidate="S2 FAA statements"]')!;
    expect(s2.querySelector('[data-boundary="end"]')).toHaveTextContent("This source gives no time for this boundary.");
  });
});

describe("conflicting claims", () => {
  it("finds the end-time conflict between C02 and C04 from the evidence, and no start-time conflict", () => {
    expect(quotedPart('FAA STATEMENT 8:50 a.m. EST: "The ground stop has been lifted."')).toBe("The ground stop has been lifted.");
    expect(quotedPart("at 9:07 a.m. EST")).toBe("at 9:07 a.m. EST");
    const conflicts = findConflicts(INCIDENT, CLAIMS);
    expect(conflicts.map((c) => c.boundary)).toEqual(["end"]);
    const sides = conflicts[0]!.readings.map((r) => [r.candidate, r.boundary.model_reading_utc, r.claims.map((c) => c.id)]);
    expect(sides).toEqual([
      ["S1 Nolen testimony", "2023-01-11T14:07:00Z", ["C02"]],
      ["S2 FAA statements", "2023-01-11T13:50:00Z", ["C04"]],
    ]);
    const partners = conflictPartners(conflicts);
    expect(Object.fromEntries(partners)).toEqual({ C02: [{ with: ["C04"], boundary: "end" }], C04: [{ with: ["C02"], boundary: "end" }] });
    const s1Start = INCIDENT.ground_stop.candidates[0]!.start!;
    expect(claimsBehind(INCIDENT.ground_stop.candidates[0]!.source_id, s1Start, CLAIMS).map((c) => c.id)).toEqual(["C01"]);
  });

  it("finds no conflict when the candidates agree", () => {
    const agree = structuredClone(INCIDENT);
    agree.ground_stop.candidates[1]!.end!.model_reading_utc = "2023-01-11T14:07:00Z";
    expect(findConflicts(agree, CLAIMS)).toEqual([]);
  });

  it("shows the conflict visibly, side by side, and flags both claims and their timeline events", async () => {
    await renderEvidence();
    const panel = document.querySelector<HTMLElement>('[data-conflict="end"]')!;
    expect(panel).toHaveAttribute("role", "note");
    expect(within(panel).getAllByText("conflict")[0]).toHaveClass("badge-conflict");
    expect(panel).toHaveTextContent("The sources give different times for the end of the ground stop");
    const sides = [...panel.querySelectorAll<HTMLElement>(".conflict-side")];
    expect(sides).toHaveLength(2);
    expect(sides[0]).toHaveTextContent("2023-01-11 14:07Z");
    expect(sides[0]).toHaveTextContent("C02");
    expect(sides[1]).toHaveTextContent("2023-01-11 13:50Z");
    expect(sides[1]).toHaveTextContent("C04");
    expect(sides[1]).toHaveTextContent("It conflicts with the 9:07 a.m. EST in C02.");
    expect(claimCard("C02")).toHaveClass("claim-conflict");
    expect(claimCard("C02")!.querySelector('[data-field="conflict"]')).toHaveTextContent("conflicts with C04 (ground-stop end)");
    expect(claimCard("C04")!.querySelector('[data-field="conflict"]')).toHaveTextContent("conflicts with C02 (ground-stop end)");
    for (const id of ["C01", "C03", "C05", "C08", "C09"]) expect(claimCard(id)).not.toHaveClass("claim-conflict");
    const flagged = [...document.querySelectorAll<HTMLElement>('[data-event][data-conflict="true"]')].map((e) => e.getAttribute("data-event"));
    expect(flagged).toEqual(["tl-05", "tl-06"]); // C04 at 13:50Z and C02 at 14:07Z
  });
});

describe("the timeline", () => {
  it("is in UTC order with the original wording and Eastern time on hover", async () => {
    await renderEvidence();
    const section = screen.getByRole("heading", { name: "Timeline (UTC)" }).closest("section")!;
    const events = [...section.querySelectorAll<HTMLElement>("[data-event]")];
    expect(events.map((e) => e.getAttribute("data-event"))).toEqual(["tl-01", "tl-02", "tl-03", "tl-04", "tl-05", "tl-06", "tl-07"]);
    const nolenEnd = events[5]!.querySelector("time")!;
    expect(nolenEnd).toHaveTextContent("2023-01-11 14:07Z");
    expect(nolenEnd.getAttribute("title")).toMatch(/^9:07 a\.m\. EST \(EST\); Jan 11, 9:07 AM EST$/);
    expect(events[6]!.querySelector("time")!.getAttribute("title")).toContain("7:15 p.m. EST on 2023-01-19 (statement)");
  });
});

describe("missing data", () => {
  it("shows the regenerate instruction in place of a section, and the rest of the view", async () => {
    await renderEvidence({ "/incidents/faa-notam-2023-01-11/timeline": json(404, artifactsMissing.body) });
    const notice = screen.getByRole("status");
    expect(within(notice).getByText("python -m eventweft.runs.regenerate").tagName).toBe("CODE");
    expect(shownClaims()).toHaveLength(CLAIMS.length);
  });
});
