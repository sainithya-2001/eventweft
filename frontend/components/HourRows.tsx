/**
 * The peak-hour and recovery-hour rows shared by the Overview headline and the Simulation & Validation totals.
 * When nothing recovered within the summary window, the recovery row collapses to one line.
 */
import { LabelledText } from "@/components/Labelled";
import { formatUtc, formatUtcTime } from "@/lib/format";
import { NOT_RECOVERED } from "@/lib/headline";
import type { HourKey } from "@/lib/types";

const HOURS: { key: HourKey; text: string; label: string }[] = [
  { key: "D_raw", text: "D total", label: "attributed_data" },
  { key: "D_per_departure", text: "D per departure", label: "attributed_data" },
  { key: "M_raw", text: "M total", label: "attributed_model" },
  { key: "M_per_departure", text: "M per departure", label: "attributed_model" },
];

function HourValue({ value }: { value: string }) {
  if (!/^\d{4}-\d{2}-\d{2}T/.test(value)) return <>{value}</>;
  return (
    <time dateTime={value} title={formatUtc(value)}>
      {formatUtcTime(value)}
    </time>
  );
}

function HourItems({ hours }: { hours: Record<HourKey, string> }) {
  return HOURS.map((h) => (
    <span className="hour-item" key={h.key} data-key={h.key}>
      <span className="hour-name">{h.text}</span>
      <LabelledText label={h.label}>
        <HourValue value={hours[h.key]} />
      </LabelledText>
    </span>
  ));
}

export function PeakRow({ hours }: { hours: Record<HourKey, string> }) {
  return (
    <div className="hour-row" data-hour="peak">
      <span className="hour-row-title">Peak hour (UTC)</span>
      <HourItems hours={hours} />
    </div>
  );
}

export function RecoveryRow({ hours }: { hours: Record<HourKey, string> }) {
  if (HOURS.every((h) => hours[h.key] === NOT_RECOVERED)) {
    return (
      <div className="hour-row" data-hour="recovery">
        <span className="hour-row-title">Recovery hour</span>
        <span className="hour-item hour-item-wide">
          Not recovered within summary window (observed and modelled, total and per departure)
        </span>
      </div>
    );
  }
  return (
    <div className="hour-row" data-hour="recovery">
      <span className="hour-row-title">Recovery hour (UTC)</span>
      <HourItems hours={hours} />
    </div>
  );
}
