"use client";

/**
 * The baseline headline: one table of D, M, E, R and the percentage error, raw and per scheduled departure, with a toggle
 * between all eligible flights and the treatment that removes flights with an unknown aircraft position. E, R and the
 * percentage error use the same row, cell and type as D and M, so a miss is as visible as a match.
 */
import { useState } from "react";

import { PeakRow, RecoveryRow } from "@/components/HourRows";
import { Labelled } from "@/components/Labelled";
import {
  HEADLINE_FIELDS,
  METRIC_NAMES,
  METRICS,
  type HeadlineField,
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

const TREATMENTS = [
  { key: "included", text: "All flights" },
  { key: "excluded", text: "Excluding position-unknown" },
] as const;
type TreatmentKey = (typeof TREATMENTS)[number]["key"];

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
      <div className="table-scroll">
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
      </div>
      <PeakRow hours={position.peak_hour_utc} />
      <RecoveryRow hours={position.recovery_hour_utc} />
    </div>
  );
}
