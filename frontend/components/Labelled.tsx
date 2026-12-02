/**
 * The label system (requirement 10.1). `Labelled` is the one way a number is put on screen: the value, its unit, and a
 * chip that names its label in text and colour. An unknown label is shown as a warning chip, never hidden.
 */
import type { ReactNode } from "react";

import { formatValue, unitText } from "@/lib/format";
import { CHIP_BACKGROUND, isLabelKey, LABEL_KEYS, LABELS, type LabelKey } from "@/lib/labels";
import type { LabelledValue } from "@/lib/types";

export function LabelChip({ label }: { label: string }) {
  if (!isLabelKey(label)) {
    return (
      <span className="chip chip-unknown" data-label="unknown" title="This value came without a known label." style={{ backgroundColor: CHIP_BACKGROUND }}>
        unlabelled: {label}
      </span>
    );
  }
  const spec = LABELS[label];
  return (
    <span className="chip" data-label={label} title={spec.description} style={{ color: spec.colour, borderColor: spec.colour, backgroundColor: CHIP_BACKGROUND }}>
      <span className="chip-mark" aria-hidden="true" style={{ backgroundColor: spec.colour }} />
      {spec.text}
    </span>
  );
}

interface LabelledProps {
  v: LabelledValue;
  /** Hide the unit text (when a column header already states it). */
  hideUnit?: boolean;
}

export function Labelled({ v, hideUnit = false }: LabelledProps) {
  const text = formatValue(v.value, v.unit);
  const unit = hideUnit ? "" : unitText(v.unit);
  const undefinedValue = v.value === null;
  return (
    <span className="labelled" data-label={v.label}>
      <span className={undefinedValue ? "labelled-value labelled-undefined" : "labelled-value"}>{text}</span>
      {unit && !undefinedValue ? (
        <>
          {" "}
          <span className="labelled-unit">{unit}</span>
        </>
      ) : null}{" "}
      <LabelChip label={v.label} />
    </span>
  );
}

/** A non-numeric value that still belongs to a labelled quantity, such as the peak hour of D. */
export function LabelledText({ label, children }: { label: LabelKey | string; children: ReactNode }) {
  return (
    <span className="labelled" data-label={label}>
      <span className="labelled-value">{children}</span>{" "}
      <LabelChip label={label} />
    </span>
  );
}

export function LabelLegend() {
  return (
    <dl className="legend" aria-label="Number labels">
      {LABEL_KEYS.map((key) => (
        <div className="legend-row" key={key}>
          <dt>
            <LabelChip label={key} />
          </dt>
          <dd>{LABELS[key].description}</dd>
        </div>
      ))}
    </dl>
  );
}
