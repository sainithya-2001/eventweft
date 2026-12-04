/**
 * The Overview hero: what it states and draws, derived only from API (or snapshot) responses. Nothing here is typed in.
 *
 * - The ground-stop duration and times are the selected window in the incident (`ground_stop.selected`).
 * - The share reproduced (M ÷ D) and D are the baseline validation record's window totals.
 * - The gap between the two official end times is the difference between the candidates' end readings, from the same
 *   conflict analysis the Evidence view uses (`findConflicts`).
 * - The "woven strands" figure uses the baseline detail's hourly network series on one continuous UTC axis, the same
 *   axis rule as the Simulation & Validation hero chart (`timeScale`: first recorded hour, or the window start if
 *   earlier, to the end of the last hour, or the window end if later; missing hours keep their width as a gap).
 */
import { findConflicts, type Conflict } from "@/lib/evidence";
import { reproducedShare } from "@/lib/headline";
import type { Claim, Incident, LabelledValue, Source, TimelineEvent, ValidationSummary } from "@/lib/types";
import { contiguousRuns, DEFAULTS, seriesOf, timeScale, type Detail } from "@/lib/validation";

const MINUTE = 60_000;
const ms = (iso: string) => new Date(iso).getTime();

export interface HeroHour {
  hour: string;
  D: LabelledValue;
  M: LabelledValue;
  R: LabelledValue;
}

export interface HeroEvent {
  id: string;
  claimId: string;
  time: string;
  title: string;
  href: string;
}

export interface HeroFigure {
  t0: number;
  t1: number;
  hours: HeroHour[];
  /** Start of each run of consecutive hours, so the lanes break where the record has no row. */
  runStarts: string[];
  events: HeroEvent[];
  /** Timeline events outside the axis, listed beside the figure instead of drawn. */
  outside: HeroEvent[];
  band: { start: string; end: string };
  /** The summary window's start: hours before it are drawn but are outside the model. */
  windowStart: string;
  /** Candidate boundary readings that a timeline claim states: where the evidence lane is stitched to the data. */
  stitches: { time: string; claimIds: string[] }[];
  conflict: { boundary: "start" | "end"; times: string[]; claimIds: string[] } | null;
}

export interface Hero {
  start: string;
  end: string;
  duration: { minutes: number; text: string };
  share: LabelledValue;
  D: LabelledValue;
  controlDays: { count: number; allWednesdays: boolean };
  gap: LabelledValue | null;
  figure: HeroFigure | null;
}

export function durationText(minutes: number): string {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return h ? `${h} h ${m} min` : `${m} min`;
}

const NUMBER_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"];
export function numberWord(n: number): string {
  return NUMBER_WORDS[n] ?? String(n);
}

export function heroOf(
  incident: Incident,
  claims: Claim[],
  timeline: TimelineEvent[],
  baseline: ValidationSummary,
  detail: Detail | null,
): Hero | null {
  const sel = incident.ground_stop.selected;
  if (!sel.start_utc || !sel.end_utc) return null;
  const minutes = Math.round((ms(sel.end_utc) - ms(sel.start_utc)) / MINUTE);
  const position = baseline.positions.included;

  const conflicts = findConflicts(incident, claims);
  const endConflict = conflicts.find((c) => c.boundary === "end") ?? null;
  const endTimes = endConflict ? endConflict.readings.map((r) => ms(r.boundary.model_reading_utc)) : [];
  const gap: LabelledValue | null = endTimes.length >= 2
    ? { value: Math.round((Math.max(...endTimes) - Math.min(...endTimes)) / MINUTE), label: "modelled", unit: "minutes" }
    : null; // fmt: skip

  const used = detail?.control_days.used ?? [];
  return {
    start: sel.start_utc,
    end: sel.end_utc,
    duration: { minutes, text: durationText(minutes) },
    share: reproducedShare(position),
    D: position.headline.total_excess_departure_delay_minutes.D,
    controlDays: { count: used.length, allWednesdays: used.length > 0 && used.every((d) => new Date(`${d}T12:00:00Z`).getUTCDay() === 3) },
    gap,
    figure: detail ? figureOf(incident, timeline, detail, endConflict) : null,
  };
}

function figureOf(incident: Incident, timeline: TimelineEvent[], detail: Detail, conflict: Conflict | null): HeroFigure | null {
  const points = seriesOf(detail, null, DEFAULTS);
  if (points.length === 0) return null;
  const sel = incident.ground_stop.selected;
  const band = { start: sel.start_utc!, end: sel.end_utc! };
  const scale = timeScale(points, detail.summary_window_utc, [{ variant: "baseline", text: "", start: band.start, end: band.end, selected: true }]);
  const rows = new Map(detail.positions.included.hourly_network.map((h) => [h.hour_utc, h.total_excess_departure_delay_minutes]));
  const hours: HeroHour[] = points.map((p) => ({ hour: p.hour, D: p.D, M: p.M, R: rows.get(p.hour)!.R }));

  const toEvent = (e: TimelineEvent): HeroEvent => ({ id: e.id, claimId: e.claim_id, time: e.time_utc, title: e.title ?? "", href: `/evidence#claim-${e.claim_id}` });
  const sorted = [...timeline].sort((a, b) => ms(a.time_utc) - ms(b.time_utc) || a.id.localeCompare(b.id));
  const inside = (e: TimelineEvent) => ms(e.time_utc) >= scale.t0 && ms(e.time_utc) <= scale.t1;

  // Every candidate boundary reading that a timeline claim states becomes a stitch through all four lanes.
  const readings = new Set(incident.ground_stop.candidates.flatMap((c) => [c.start?.model_reading_utc, c.end?.model_reading_utc]).filter((t): t is string => !!t));
  const stitchMap = new Map<string, string[]>();
  for (const e of sorted) {
    if (!readings.has(e.time_utc) || !inside(e)) continue;
    stitchMap.set(e.time_utc, [...(stitchMap.get(e.time_utc) ?? []), e.claim_id]);
  }
  return {
    t0: scale.t0,
    t1: scale.t1,
    hours,
    runStarts: contiguousRuns(points).map((run) => run[0]!.hour),
    events: sorted.filter(inside).map(toEvent),
    outside: sorted.filter((e) => !inside(e)).map(toEvent),
    band,
    windowStart: detail.summary_window_utc.start,
    stitches: [...stitchMap].map(([time, claimIds]) => ({ time, claimIds })).sort((a, b) => ms(a.time) - ms(b.time)),
    conflict: conflict
      ? {
          boundary: conflict.boundary,
          times: [...new Set(conflict.readings.map((r) => r.boundary.model_reading_utc))].sort(),
          claimIds: [...new Set(conflict.readings.flatMap((r) => r.claims.map((c) => c.id)))].sort(),
        }
      : null,
  };
}

/** Primary sources first, then secondary, each group oldest first (undated last), ties by title. */
export function orderSources(sources: Source[]): Source[] {
  const rank = (s: Source) => (s.source_type === "primary" ? 0 : s.source_type === "secondary" ? 1 : 2);
  const date = (s: Source) => s.published_on ?? "9999-99-99";
  return [...sources].sort((a, b) => rank(a) - rank(b) || date(a).localeCompare(date(b)) || a.title.localeCompare(b.title));
}
