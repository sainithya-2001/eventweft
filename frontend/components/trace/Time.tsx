import { formatEastern, formatUtcTime } from "@/lib/format";

/** A time of day in UTC as a <time> element; the title gives the same instant in US Eastern time. */
export function Time({ iso }: { iso: string }) {
  return (
    <time dateTime={iso} title={formatEastern(iso)}>
      {formatUtcTime(iso)}
    </time>
  );
}

export function OptionalTime({ iso, missing = "none" }: { iso: string | null | undefined; missing?: string }) {
  return iso ? <Time iso={iso} /> : <span className="muted">{missing}</span>;
}
