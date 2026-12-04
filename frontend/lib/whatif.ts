/**
 * "What if?": the frozen variant runs that describe a different response (a different ground-stop window or release),
 * each compared with the baseline using the same model. Only existing frozen records are read; nothing is run.
 *
 * A response variant is one with the baseline's rate table and different ground-stop windows. The rate variants (p90,
 * p99, peak) change calibration, not the response, so they are left out here and stay in the sensitivity table.
 *
 * Every number comes from the records: M from each record's window totals, the 17 minutes from the two candidate end
 * times, the 52 minutes from the staggered variant's windows (written into the frozen record from the replay config).
 */
import { BASELINE_SHARE_UNIT } from "@/lib/format";
import { reproducedShare } from "@/lib/headline";
import type { Incident, LabelledValue, ValidationSummary } from "@/lib/types";

const MINUTE = 60_000;
const ms = (iso: string) => new Date(iso).getTime();
const METRIC = "total_excess_departure_delay_minutes" as const;

/** A ground-stop window as the API returns it; `airport_codes` is set when the window covers only some airports. */
interface Window {
  start_utc: string;
  end_utc: string;
  airport_codes?: string[] | null;
}

function windowsOf(r: ValidationSummary): Window[] {
  return (r.ground_stop?.windows ?? []) as Window[];
}

export interface WhatIfCard {
  variant: string;
  kind: "earlier_lift" | "staggered_release" | "other";
  /** Plain-language description, as parts so the number in it can carry its chip. */
  before: string;
  minutes: LabelledValue | null;
  after: string;
  /** The UTC time the description names, shown as a <time>. */
  time: string | null;
  timeNote: string;
  M: LabelledValue;
  /** Baseline M minus variant M: positive when the variant has less modelled excess. */
  difference: LabelledValue;
  /** The difference as a share of baseline M. */
  differenceShare: LabelledValue;
  /** Earlier-lift variants only: the difference per minute of earlier release, rounded to the nearest 100. */
  perMinute: LabelledValue | null;
}

export interface WhatIf {
  cards: WhatIfCard[];
  share: LabelledValue; // baseline M ÷ D
}

function sameWindows(a: Window[], b: Window[]): boolean {
  const key = (w: Window) => `${w.start_utc}/${w.end_utc}/${(w.airport_codes ?? []).join(",")}`;
  return a.map(key).sort().join("|") === b.map(key).sort().join("|");
}

/** Airport codes in the order the variant's own description names them (the config's order), else as given. */
function inDescriptionOrder(codes: string[], description: string | null | undefined): string[] {
  const text = description ?? "";
  return [...codes].sort((a, b) => (text.indexOf(a) < 0 ? 1e9 : text.indexOf(a)) - (text.indexOf(b) < 0 ? 1e9 : text.indexOf(b)));
}

function joinAnd(items: string[]): string {
  return items.length <= 1 ? (items[0] ?? "") : `${items.slice(0, -1).join(", ")} and ${items.at(-1)}`;
}

export function whatIfOf(records: ValidationSummary[], incident: Incident | null): WhatIf | null {
  const baseline = records.find((r) => r.variant === "baseline");
  if (!baseline) return null;
  const baseM = baseline.positions.included.headline[METRIC].M;
  const baseWindows = windowsOf(baseline);
  if (baseWindows.length === 0) return null;
  const baseEnd = Math.max(...baseWindows.map((w) => ms(w.end_utc)));
  const cards: WhatIfCard[] = [];
  for (const r of records) {
    const windows = windowsOf(r);
    if (r.variant === "baseline" || r.rate_table !== baseline.rate_table || windows.length === 0 || sameWindows(windows, baseWindows)) continue;
    const M = r.positions.included.headline[METRIC].M;
    const diff = baseM.value === null || M.value === null ? null : baseM.value - M.value;
    const card: WhatIfCard = {
      variant: r.variant, kind: "other", before: r.description ?? r.variant, minutes: null, after: "", time: null, timeNote: "",
      M,
      difference: { value: diff, label: "modelled", unit: "minutes" },
      differenceShare: { value: diff === null || !baseM.value ? null : diff / baseM.value, label: "modelled", unit: BASELINE_SHARE_UNIT },
      perMinute: null,
    }; // fmt: skip
    const partial = windows.filter((w) => w.airport_codes && w.airport_codes.length);
    if (windows.length === 1 && !windows[0]!.airport_codes) {
      // the whole stop ends at a different time: name it by the candidate whose end reading it is
      const end = windows[0]!.end_utc;
      const earlier = Math.round((baseEnd - ms(end)) / MINUTE);
      const candidate = incident?.ground_stop.candidates.find((c) => c.end?.model_reading_utc === end) ?? null;
      const selectedEnd = incident?.ground_stop.selected.end_utc ?? null;
      // the minutes come from the two candidate end times when both are known, else from the windows
      const minutes = candidate && selectedEnd ? Math.round((ms(selectedEnd) - ms(candidate.end!.model_reading_utc)) / MINUTE) : earlier;
      card.kind = minutes > 0 ? "earlier_lift" : "other";
      card.before = "Stop lifted ";
      card.minutes = { value: Math.abs(minutes), label: "modelled", unit: "minutes" };
      card.after = minutes > 0 ? " earlier" : " later";
      card.time = end;
      card.timeNote = candidate ? `the ${candidate.label.replace(/^S\d+\s+/, "").replace(/statements$/i, "statement")} time` : "";
      if (minutes > 0 && diff !== null) card.perMinute = { value: Math.round(diff / minutes / 100) * 100, label: "modelled", unit: "minutes" };
    } else if (partial.length) {
      // some airports are released earlier than the rest
      const rest = windows.find((w) => !w.airport_codes) ?? null;
      const early = partial[0]!;
      const codes = inDescriptionOrder(early.airport_codes!, r.description);
      const minutes = rest ? Math.round((ms(rest.end_utc) - ms(early.end_utc)) / MINUTE) : null;
      card.kind = "staggered_release";
      card.before = `${joinAnd(codes)} released `;
      card.minutes = minutes === null ? null : { value: minutes, label: "modelled", unit: "minutes" };
      card.after = " before the other airports";
      card.time = early.end_utc;
      card.timeNote = "";
    }
    cards.push(card);
  }
  return { cards, share: reproducedShare(baseline.positions.included) };
}
