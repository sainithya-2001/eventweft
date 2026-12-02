"use client";

/**
 * The baseline headline: one table of D, M, E, R and the percentage error, raw and per scheduled departure, with a toggle
 * between all eligible flights and the treatment that removes flights with an unknown aircraft position. E, R and the
 * percentage error use the same row, cell and type as D and M, so a miss is as visible as a match.
 */
import { useState } from "react";

import { Labelled, LabelledText } from "@/components/Labelled";
import { formatUtc, formatUtcTime } from "@/lib/format";
import { NOT_RECOVERED } from "@/lib/headline";
import {
  HEADLINE_FIELDS,
  METRIC_NAMES,
  METRICS,
  type HeadlineField,
  type HourKey,
  type PositionSummary,
  type ValidationSummary,
} from "@/lib/types";

const FIELD_TEXT: Record<HeadlineField, string> = {
  observed: "Observed on Jan 11",
  control_mean: "Control-day mean",
  D: "D: observed excess",
  M: "M: modelled excess",
  E: "E = M − D",
  R: "R = D − M (not reproduced)",
  percentage_error: "Percentage error (E / D)",
};

const HOURS: { key: HourKey; text: string; label: string }[] = [
  { key: "D_raw", text: "D total", label: "attributed_data" },
  { key: "D_per_departure", text: "D per departure", label: "attributed_data" },
  { key: "M_raw", text: "M total", label: "attributed_model" },
  { key: "M_per_departure", text: "M per departure", label: "attributed_model" },
];

export const TREATMENTS = [
  { key: "included", text: "All flights" },
  { key: "excluded", text: "Excluding position-unknown" },
] as const;
export type TreatmentKey = (typeof TREATMENTS)[number]["key"];

function HourValue({ value }: { value: string }) {
  if (!/^\d{4}-\d{2}-\d{2}T/.test(value)) return <>{value}</>;
  return (
    <time dateTime={value} title={formatUtc(value)}>
      {formatUtcTime(value)}
    </time>
  );
}

function PeakRow({ position }: { position: PositionSummary }) {
  return (
    <div className="hour-row" data-hour="peak">
      <span className="hour-row-title">Peak hour (UTC)</span>
      {HOURS.map((h) => (
        <span className="hour-item" key={h.key} data-key={h.key}>
          <span className="hour-name">{h.text}</span>
          <LabelledText label={h.label}>
            <HourValue value={position.peak_hour_utc[h.key]} />
          </LabelledText>
        </span>
      ))}
    </div>
  );
}

function RecoveryRow({ position }: { position: PositionSummary }) {
  const values = HOURS.map((h) => position.recovery_hour_utc[h.key]);
  if (values.every((v) => v === NOT_RECOVERED)) {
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
      {HOURS.map((h) => (
        <span className="hour-item" key={h.key} data-key={h.key}>
          <span className="hour-name">{h.text}</span>
          <LabelledText label={h.label}>
            <HourValue value={position.recovery_hour_utc[h.key]} />
          </LabelledText>
        </span>
      ))}
    </div>
  );
}

export function BaselineHeadline({ baseline }: { baseline: ValidationSummary }) {
  const [treatment, setTreatment] = useState<TreatmentKey>("included");
  const position = baseline.positions[treatment];
  return (
    <div className="baseline" data-treatment={treatment}>
      <div className="toggle" role="group" aria-label="Flights included">
        {TREATMENTS.map((t) => (
          <button
            key={t.key}
            type="button"
            className="toggle-button"
            aria-pressed={treatment === t.key}
            onClick={() => setTreatment(t.key)}
          >
            {t.text}
          </button>
        ))}
      </div>
      <table className="headline">
        <thead>
          <tr>
            <th scope="col">Quantity</th>
            {METRICS.map((m) => (
              <th scope="col" key={m}>
                {METRIC_NAMES[m]}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {HEADLINE_FIELDS.map((field) => (
            <tr key={field} data-field={field}>
              <th scope="row">{FIELD_TEXT[field]}</th>
              {METRICS.map((m) => (
                <td key={m}>
                  <Labelled v={position.headline[m][field]} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <PeakRow position={position} />
      <RecoveryRow position={position} />
    </div>
  );
}
