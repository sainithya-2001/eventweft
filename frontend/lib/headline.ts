/** Values derived for display from a validation record. Nothing here interprets them. */
import { SHARE_UNIT } from "@/lib/format";
import type { HourKey, LabelledValue, PositionSummary, ValidationSummary } from "@/lib/types";

export const NOT_RECOVERED = "not recovered within summary window";
const HOUR_KEYS: HourKey[] = ["D_raw", "D_per_departure", "M_raw", "M_per_departure"];

export function baselineOf(records: ValidationSummary[]): ValidationSummary | undefined {
  return records.find((r) => r.variant === "baseline");
}

/** M / D over the window, total minutes: the share of the observed excess the model reproduces. Undefined if D is 0 or missing. */
export function reproducedShare(position: PositionSummary): LabelledValue {
  const h = position.headline.total_excess_departure_delay_minutes;
  const m = h.M.value;
  const d = h.D.value;
  const value = m === null || d === null || d === 0 ? null : m / d;
  return { value, label: "attributed_model", unit: SHARE_UNIT };
}

export function neverRecovered(position: PositionSummary): boolean {
  return HOUR_KEYS.every((k) => position.recovery_hour_utc[k] === NOT_RECOVERED);
}
