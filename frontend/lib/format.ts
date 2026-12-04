/** Number and time formatting. Undefined values are shown as "undefined", never as 0 (design 8.1). */

export const UNDEFINED_TEXT = "undefined";
const MINUS = "\u2212";

function signed(text: string): string {
  return text.replace(/^-/, MINUS);
}

const integer = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const twoDecimals = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const percent = new Intl.NumberFormat("en-US", { style: "percent", minimumFractionDigits: 1, maximumFractionDigits: 1 });
const wholePercent = new Intl.NumberFormat("en-US", { style: "percent", maximumFractionDigits: 0 });

/** Unit of the share of the observed excess that the model reproduces, M / D. */
export const SHARE_UNIT = "fraction (M / D)";
/** Unit of a What-if difference as a share of the baseline's M. */
export const BASELINE_SHARE_UNIT = "fraction of baseline M";

/** Short unit text shown after a number. */
export function unitText(unit: string | undefined): string {
  switch (unit) {
    case undefined:
      return "";
    case "minutes":
      return "min";
    case "minutes per scheduled departure":
      return "min / scheduled departure";
    case "fraction (E / D)":
    case SHARE_UNIT:
      return "of D";
    case BASELINE_SHARE_UNIT:
      return "of baseline M";
    default:
      return unit;
  }
}

/** A number in the precision its unit calls for. */
export function formatValue(value: number | null | undefined, unit: string | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return UNDEFINED_TEXT;
  if (unit === "fraction (E / D)") return signed(percent.format(value));
  if (unit === SHARE_UNIT) return signed(wholePercent.format(value));
  if (unit === BASELINE_SHARE_UNIT) return signed(percent.format(value));
  if (unit === "minutes per scheduled departure") return signed(twoDecimals.format(value));
  if (Number.isInteger(value) || unit === "minutes" || unit === "flights" || unit === "airports") {
    return signed(integer.format(value));
  }
  return signed(twoDecimals.format(value));
}

const exactMinutes = new Intl.NumberFormat("en-US", { minimumFractionDigits: 0, maximumFractionDigits: 2 });

/**
 * Minutes of one flight, with the two decimals the run stores (trailing zeros dropped). `formatValue` rounds minutes to
 * whole numbers, which suits totals but would make one flight's four components look as if they do not add up.
 */
export function formatMinutesExact(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return UNDEFINED_TEXT;
  return signed(exactMinutes.format(value));
}

/** "2023-01-11 12:15Z" from an ISO UTC timestamp. */
export function formatUtc(iso: string): string {
  const m = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(?::\d{2})?Z$/.exec(iso);
  return m ? `${m[1]} ${m[2]}Z` : iso;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "Jan 11 12:00Z" from an ISO UTC timestamp. */
export function formatShortUtc(iso: string): string {
  const m = /^\d{4}-(\d{2})-(\d{2})T(\d{2}:\d{2})/.exec(iso);
  if (!m) return iso;
  return `${MONTHS[Number(m[1]) - 1] ?? m[1]} ${Number(m[2])} ${m[3]}Z`;
}

/** "12:15Z" from an ISO UTC timestamp. */
export function formatUtcTime(iso: string): string {
  const m = /T(\d{2}:\d{2})/.exec(iso);
  return m ? `${m[1]}Z` : iso;
}

/** The same instant in US Eastern time, for tooltips. Jan 11, 2023 was on EST. */
export function formatEastern(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  }).format(d);
}

/** "Wednesday, January 11, 2023" from "2023-01-11". */
export function formatLongDate(day: string): string {
  const d = new Date(`${day}T12:00:00Z`);
  if (Number.isNaN(d.getTime())) return day;
  return new Intl.DateTimeFormat("en-US", { timeZone: "UTC", weekday: "long", year: "numeric", month: "long", day: "numeric" }).format(d);
}

/** Whole hours between two ISO timestamps. */
export function hoursBetween(start: string, end: string): number {
  return Math.round((new Date(end).getTime() - new Date(start).getTime()) / 3_600_000);
}
