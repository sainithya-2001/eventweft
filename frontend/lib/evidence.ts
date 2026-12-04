/**
 * Evidence & Timeline data (requirement 11.2, design 10.2): claims, sources, timeline and the ground-stop candidates.
 *
 * Conflicts are found from the evidence, not listed by hand. Each ground-stop candidate reads one boundary (start or end)
 * from a source's wording. The claims behind a reading are the claims citing that source whose excerpt contains the
 * quoted wording and whose valid time equals the reading. When two candidates read the same boundary at different times,
 * the claims behind those readings conflict.
 */
import { apiBaseUrl, apiGet, type ApiResult, type Fetcher } from "@/lib/api";
import { INCIDENT_ID } from "@/lib/overview";
import type { CandidateBoundary, Claim, Incident, Source, TimelineEvent } from "@/lib/types";

export interface EvidenceData {
  incident: ApiResult<Incident>;
  claims: ApiResult<Claim[]>;
  sources: ApiResult<Source[]>;
  timeline: ApiResult<TimelineEvent[]>;
}

export async function loadEvidence(fetcher: Fetcher = fetch, base: string = apiBaseUrl(), incidentId: string = INCIDENT_ID): Promise<EvidenceData> {
  const id = encodeURIComponent(incidentId);
  const [incident, claims, sources, timeline] = await Promise.all([
    apiGet<Incident>(`/incidents/${id}`, fetcher, base),
    apiGet<Claim[]>(`/incidents/${id}/claims`, fetcher, base),
    apiGet<Source[]>(`/incidents/${id}/sources`, fetcher, base),
    apiGet<TimelineEvent[]>(`/incidents/${id}/timeline`, fetcher, base),
  ]);
  return { incident, claims, sources, timeline };
}

// --- ground-stop candidates ------------------------------------------------------------------------------------

export type Boundary = "start" | "end";
export const BOUNDARIES: Boundary[] = ["start", "end"];

/** The quoted passage of a wording, or the whole wording. */
export function quotedPart(wording: string): string {
  const m = /"([^"]+)"/.exec(wording);
  return m?.[1] ?? wording;
}

export function claimsBehind(sourceId: string, boundary: CandidateBoundary, claims: Claim[]): Claim[] {
  const passage = quotedPart(boundary.wording);
  return claims.filter(
    (c) =>
      c.valid_time === boundary.model_reading_utc &&
      (c.sources ?? []).some((s) => s.source_id === sourceId && (s.excerpt ?? "").includes(passage)),
  );
}

/**
 * What a claim is about, read from its own wording: ordering the stop (start) or lifting it (end). A claim that uses both
 * kinds of word, or neither, is about neither boundary, so it is never offered as support for one.
 */
const ABOUT_START = /\b(order|orders|ordered|ordering)\b/i;
const ABOUT_END = /\b(lift|lifts|lifted|lifting|resume|resumes|resumed|resuming)\b/i;

export function isAboutBoundary(claim: Claim, boundary: Boundary): boolean {
  const start = ABOUT_START.test(claim.text);
  const end = ABOUT_END.test(claim.text);
  return boundary === "start" ? start && !end : end && !start;
}

/**
 * Claims from other sources that support a candidate's reading of one boundary: the claim is about that boundary (its
 * wording orders or lifts the stop, `isAboutBoundary`), it states the reading's time as its valid time, and it does not cite
 * the candidate's own source (those claims are already behind the reading). A claim's own uncertainty note travels with it:
 * a statement or notice time is an upper bound, not the time of the order or the lift. This is corroboration of a time, not
 * a new reading: it never changes the candidates, the conflicts or the selected window. A date-only claim never matches.
 */
export function supportingClaims(sourceId: string, boundary: CandidateBoundary, claims: Claim[], which: Boundary): Claim[] {
  return claims.filter(
    (c) => c.valid_time === boundary.model_reading_utc && isAboutBoundary(c, which) && !(c.sources ?? []).some((s) => s.source_id === sourceId),
  );
}

export interface Reading {
  candidate: string;
  sourceId: string;
  boundary: CandidateBoundary;
  claims: Claim[];
}

export interface Conflict {
  boundary: Boundary;
  readings: Reading[];
}

export function findConflicts(incident: Incident, claims: Claim[]): Conflict[] {
  const out: Conflict[] = [];
  for (const boundary of BOUNDARIES) {
    const readings: Reading[] = [];
    for (const c of incident.ground_stop.candidates) {
      const b = c[boundary];
      if (b) readings.push({ candidate: c.label, sourceId: c.source_id, boundary: b, claims: claimsBehind(c.source_id, b, claims) });
    }
    const times = new Set(readings.map((r) => r.boundary.model_reading_utc));
    if (times.size > 1) out.push({ boundary, readings });
  }
  return out;
}

/** Claim id to the ids of the claims it conflicts with, and on which boundary. */
export function conflictPartners(conflicts: Conflict[]): Map<string, { with: string[]; boundary: Boundary }[]> {
  const partners = new Map<string, { with: string[]; boundary: Boundary }[]>();
  for (const conflict of conflicts) {
    for (const reading of conflict.readings) {
      const others = conflict.readings
        .filter((r) => r.boundary.model_reading_utc !== reading.boundary.model_reading_utc)
        .flatMap((r) => r.claims.map((c) => c.id));
      for (const claim of reading.claims) {
        const list = partners.get(claim.id) ?? [];
        list.push({ with: others, boundary: conflict.boundary });
        partners.set(claim.id, list);
      }
    }
  }
  return partners;
}

export function isSelected(incident: Incident, label: string): boolean {
  const c = incident.ground_stop.candidates.find((x) => x.label === label);
  const sel = incident.ground_stop.selected;
  if (!c || !sel.start_utc || !sel.end_utc) return false;
  return (c.start?.model_reading_utc ?? null) === sel.start_utc && (c.end?.model_reading_utc ?? null) === sel.end_utc;
}

// --- filters --------------------------------------------------------------------------------------------------------

export const CLASSIFICATION_ORDER = ["reported", "inferred", "assumed", "hypothetical", "confirmed"];
export const SOURCE_TYPE_ORDER = ["primary", "secondary"];

function ordered(values: Iterable<string>, order: string[]): string[] {
  return [...new Set(values)].sort((a, b) => {
    const ia = order.indexOf(a);
    const ib = order.indexOf(b);
    return (ia < 0 ? order.length : ia) - (ib < 0 ? order.length : ib) || a.localeCompare(b);
  });
}

export function classificationsOf(claims: Claim[]): string[] {
  return ordered(claims.map((c) => c.classification), CLASSIFICATION_ORDER);
}

export function sourceTypesOf(claims: Claim[]): string[] {
  return ordered(claims.flatMap((c) => (c.sources ?? []).map((s) => s.source_type)), SOURCE_TYPE_ORDER);
}

/** A claim is shown when its classification is selected and at least one of its sources has a selected type. */
export function filterClaims(claims: Claim[], classifications: Set<string>, sourceTypes: Set<string>): Claim[] {
  return claims.filter(
    (c) => classifications.has(c.classification) && (c.sources ?? []).some((s) => sourceTypes.has(s.source_type)),
  );
}
