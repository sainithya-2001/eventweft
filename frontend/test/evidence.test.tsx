/** Evidence & Timeline rendered from the recorded API responses (test/fixtures/api). */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { EvidenceView } from "@/components/EvidenceView";
import { sortEvents } from "@/components/Timeline";
import { claimsBehind, conflictPartners, filterClaims, findConflicts, isAboutBoundary, isSelected, loadEvidence, quotedPart, supportingClaims } from "@/lib/evidence";
import type { Claim, Incident, TimelineEvent } from "@/lib/types";

import artifactsMissing from "./fixtures/api/artifacts_missing.json";
import claimsFixture from "./fixtures/api/claims.json";
import incidentFixture from "./fixtures/api/incident.json";
import timelineFixture from "./fixtures/api/timeline.json";
import { unlabelledValues } from "./label-rules";
import { BASE, json, recordedFetcher } from "./recorded";

const CLAIMS = claimsFixture.body as Claim[];
const INCIDENT = incidentFixture.body as Incident;
const TIMELINE = timelineFixture.body as TimelineEvent[];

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
    const withType = (type: string) => CLAIMS.filter((c) => (c.sources ?? []).some((s) => s.source_type === type)).map((c) => c.id);
    expect(shownClaims()).toEqual(withType("primary")); // the claims with a primary source
    expect(withType("primary")).toEqual(["C01", "C02", "C03", "C04", "C05", "C06", "C13", "C14", "C16"]);
    expect(screen.getByText("Showing the claims that match the filters.")).toBeInTheDocument();
    fireEvent.click(within(filters).getByRole("checkbox", { name: "secondary" }));
    fireEvent.click(within(filters).getByRole("checkbox", { name: "primary" }));
    expect(shownClaims()).toEqual(withType("secondary"));
    expect(withType("secondary")).toEqual(["C07", "C08", "C09", "C10", "C11", "C12", "C15"]);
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

describe("supporting claims from other sources", () => {
  const S1 = INCIDENT.ground_stop.candidates.find((c) => c.label.startsWith("S1"))!;
  const S2 = INCIDENT.ground_stop.candidates.find((c) => c.label.startsWith("S2"))!;

  it("finds the AOPA notice (C15, P-0009) at the S1 end reading, and the agreeing start claims, and nothing at the S2 end", () => {
    const ids = (sourceId: string, b: NonNullable<typeof S1.end>, which: "start" | "end") => supportingClaims(sourceId, b, CLAIMS, which).map((c) => c.id);
    expect(ids(S1.source_id, S1.end!, "end")).toEqual(["C15"]); // 9:07 a.m., read as Eastern: 14:07Z, the S1 end reading
    expect(ids(S2.source_id, S2.end!, "end")).toEqual([]); // nothing else states 13:50Z
    expect(ids(S1.source_id, S1.start!, "start")).toEqual(["C05"]); // the S2 7:15 a.m. statement agrees with the S1 start
    expect(ids(S2.source_id, S2.start!, "start")).toEqual(["C01"]);
    // it needs the same time: C03 (EWR/ATL, 13:15Z) and the other dated claims are never offered
    expect(CLAIMS.find((c) => c.id === "C15")!.valid_time).toBe(S1.end!.model_reading_utc);
    const allSupporting = new Set([...ids(S1.source_id, S1.end!, "end"), ...ids(S2.source_id, S2.end!, "end"), ...ids(S1.source_id, S1.start!, "start"), ...ids(S2.source_id, S2.start!, "start")]);
    expect([...allSupporting].sort()).toEqual(["C01", "C05", "C15"]);
  });

  it("links a claim only when its own wording is about that boundary: C01 and C05 order the stop, C15 lifts it", () => {
    const claim = (id: string) => CLAIMS.find((c) => c.id === id)!;
    for (const id of ["C01", "C05"]) expect(isAboutBoundary(claim(id), "start"), id).toBe(true);
    for (const id of ["C01", "C05"]) expect(isAboutBoundary(claim(id), "end"), id).toBe(false);
    for (const id of ["C02", "C04", "C15"]) expect(isAboutBoundary(claim(id), "end"), id).toBe(true);
    for (const id of ["C02", "C04", "C15"]) expect(isAboutBoundary(claim(id), "start"), id).toBe(false);
    // the claims that state a time and are about neither boundary are never support
    for (const id of ["C13", "C14"]) expect([isAboutBoundary(claim(id), "start"), isAboutBoundary(claim(id), "end")], id).toEqual([false, false]);
  });

  it("does not link a claim that has the same time but is about something else, about the other boundary, or about both", () => {
    const start = S1.start!; // 12:15Z
    const other = (id: string, text: string): Claim => ({ ...CLAIMS.find((c) => c.id === "C05")!, id, text });
    const claims = [
      other("X1", "The FAA held a media briefing."), // the right time, not about the stop
      other("X2", "The FAA said the ground stop had been lifted."), // about the end, at the start reading's time
      other("X3", "The FAA ordered the stop and lifted it."), // both boundaries: ambiguous
      other("X4", "The FAA ordered a ground stop."), // about the start, at the right time
      { ...other("X5", "The FAA ordered a ground stop."), valid_time: "2023-01-11" }, // about the start, but only dated to the day
      { ...other("X6", "The FAA ordered a ground stop."), valid_time: "2023-01-11T12:16:00Z" }, // about the start, a minute later
    ];
    expect(supportingClaims(S1.source_id, start, claims, "start").map((c) => c.id)).toEqual(["X4"]);
    expect(supportingClaims(S1.source_id, start, claims, "end").map((c) => c.id)).toEqual(["X2"]); // which is why the boundary is asked for
    // a claim that cites the candidate's own source is behind the reading, not a supporter of it
    expect(supportingClaims("faa-notam-statements-2023-01-11", start, claims, "start")).toEqual([]);
  });
  it("shows C15 under the S1 end reading with its caveat, and under no other boundary of S1 or S2's end", async () => {
    await renderEvidence();
    const cell = (candidate: string, boundary: string) => document.querySelector<HTMLElement>(`article[data-candidate="${candidate}"] section[data-boundary="${boundary}"]`)!;
    const support = cell(S1.label, "end").querySelector<HTMLElement>('[data-field="supporting"]')!;
    expect(support).not.toBeNull();
    expect(within(support).getByRole("link", { name: "C15" })).toHaveAttribute("href", "#claim-C15");
    expect(support).toHaveTextContent("gives the same time");
    expect(support).toHaveTextContent("It is the time of a notice, not stated as the time of the lift.");
    expect(cell(S1.label, "end")).toHaveTextContent("Supporting claims, other sources");
    expect(cell(S2.label, "end").querySelector('[data-field="supporting"]')).toBeNull();
    // the claim behind the S1 reading is still C02 alone
    expect(cell(S1.label, "end").querySelector("dd .claim-link")).toHaveTextContent("C02");
    expect(unlabelledValues(document.body)).toEqual([]);
  });

  it("does not change the selected ground stop, the readings or the conflict", async () => {
    expect(INCIDENT.ground_stop.selected).toMatchObject({ start_utc: "2023-01-11T12:15:00Z", end_utc: "2023-01-11T14:07:00Z", classification: "assumed" });
    expect(isSelected(INCIDENT, S1.label)).toBe(true);
    expect(isSelected(INCIDENT, S2.label)).toBe(false);
    const conflicts = findConflicts(INCIDENT, CLAIMS);
    expect(conflicts.map((c) => c.boundary)).toEqual(["end"]);
    expect(conflicts[0]!.readings.flatMap((r) => r.claims.map((c) => c.id)).sort()).toEqual(["C02", "C04"]); // C15 is not a reading
    await renderEvidence();
    const selected = document.querySelectorAll(".candidate-selected");
    expect([...selected].map((s) => s.getAttribute("data-candidate"))).toEqual([S1.label]);
    expect(claimCard("C15")).not.toHaveClass("claim-conflict");
    expect(claimCard("C15")).toHaveTextContent("AOPA reported that the FAA posted notice at 9:07 a.m. that the ground stop had been lifted.");
    expect(claimCard("C15")).toHaveTextContent("reported");
  });
});
describe("a date-only claim (C16, P-0019)", () => {
  const C16 = CLAIMS.find((c) => c.id === "C16")!;
  const boundaries = INCIDENT.ground_stop.candidates.flatMap((c) =>
    (["start", "end"] as const).flatMap((which) => (c[which] ? [{ candidate: c, which, b: c[which]! }] : [])),
  );

  it("is in the claims, dated to the day only, from the Nolen testimony", () => {
    expect(C16.valid_time).toBe("2023-01-11");
    expect(C16.text).toContain("the system appeared to have been restored, but formatting issues persisted");
    expect((C16.sources ?? []).map((s) => s.source_id)).toEqual(["faa-nolen-testimony-2023-02-15"]);
  });

  it("gets no timeline entry", () => {
    expect(TIMELINE.some((e) => e.claim_id === "C16")).toBe(false);
  });

  it("supports no reading, sits behind none, and is about neither boundary", () => {
    expect([isAboutBoundary(C16, "start"), isAboutBoundary(C16, "end")]).toEqual([false, false]);
    for (const { candidate, which, b } of boundaries) {
      const label = `${candidate.label} ${which}`;
      expect(supportingClaims(candidate.source_id, b, CLAIMS, which).map((c) => c.id), label).not.toContain("C16");
      expect(claimsBehind(candidate.source_id, b, CLAIMS).map((c) => c.id), label).not.toContain("C16");
    }
  });

  it("is not one of the ground-stop claims, and changes no conflict", () => {
    expect(INCIDENT.ground_stop.claim_ids).not.toContain("C16"); // the API lists claims whose text mentions the ground stop
    expect(findConflicts(INCIDENT, CLAIMS).flatMap((c) => c.readings.flatMap((r) => r.claims.map((x) => x.id)))).not.toContain("C16");
  });

  it("shows as a claim card, outside every candidate's readings and supporting claims", async () => {
    await renderEvidence();
    expect(claimCard("C16")).toHaveTextContent("formatting issues persisted");
    expect(claimCard("C16")).not.toHaveClass("claim-conflict");
    const links = [...document.querySelectorAll<HTMLElement>("article[data-candidate] a")].map((a) => a.textContent);
    expect(links).not.toContain("C16");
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
    // by time, ties by id: the AOPA notice (tl-09, C15) shares 14:07Z with the testimony (tl-06, C02)
    expect(events.map((e) => e.getAttribute("data-event"))).toEqual(["tl-01", "tl-02", "tl-03", "tl-04", "tl-05", "tl-06", "tl-09", "tl-08", "tl-07"]);
    expect(events.map((e) => e.getAttribute("data-event"))).toEqual(sortEvents(TIMELINE).map((e) => e.id));
    const nolenEnd = events[5]!.querySelector("time")!;
    expect(nolenEnd).toHaveTextContent("2023-01-11 14:07Z");
    expect(nolenEnd.getAttribute("title")).toMatch(/^9:07 a\.m\. EST \(EST\); Jan 11, 9:07 AM EST$/);
    expect(events.at(-1)!.querySelector("time")!.getAttribute("title")).toContain("7:15 p.m. EST on 2023-01-19 (statement)");
  });
  it("shows the new claims that carry a valid time: C13 at 23:30Z and C15 at 14:07Z", async () => {
    await renderEvidence();
    const section = screen.getByRole("heading", { name: "Timeline (UTC)" }).closest("section")!;
    const at = (claim: string) => [...section.querySelectorAll<HTMLElement>("[data-event]")].find((e) => within(e).queryByRole("link", { name: claim }));
    for (const c of CLAIMS.filter((x) => x.valid_time && x.valid_time.includes("T") && ["C13", "C15"].includes(x.id))) {
      const event = at(c.id)!;
      expect(event, c.id).toBeDefined();
      expect(event.querySelector("time")).toHaveAttribute("datetime", c.valid_time!);
    }
    expect(at("C14"), "C14 is dated to the testimony day only, so it is a claim and not a timeline event").toBeUndefined();
    expect(at("C15")!.querySelector("time")).toHaveTextContent("2023-01-11 14:07Z");
    expect(at("C15")!.querySelector("time")!.getAttribute("title")).toBe("9:07 a.m. (the page gives no zone; read as Eastern time) (Eastern time); Jan 11, 9:07 AM EST");
    expect(at("C13")!.querySelector("time")).toHaveTextContent("2023-01-11 23:30Z");
    expect(at("C15")).not.toHaveAttribute("data-conflict"); // it is not one of the two conflicting claims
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
