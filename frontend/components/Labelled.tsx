/**
 * The label system (requirement 10.1). `Labelled` is the one way a number is put on screen: the value, its unit, and a
 * chip that names its label in text and colour. An unknown label is shown as a warning chip, never hidden.
 */
import type { ReactNode } from "react";

import { formatMinutesExact, formatValue, unitText } from "@/lib/format";
import { CHIP_BACKGROUND, chipSpec, LABEL_KEYS, LABELS, type LabelKey } from "@/lib/labels";
import type { LabelledValue } from "@/lib/types";

export function LabelChip({ label }: { label: string }) {
  const spec = chipSpec(label);
  if (!spec) {
    return (
      <span className="chip chip-unknown" data-label="unknown" title="This value came without a known label." style={{ backgroundColor: CHIP_BACKGROUND }}>
        unlabelled: {label}
      </span>
    );
  }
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
  /** Minutes of one flight, with the decimals the run stores (two at most), not rounded to whole minutes. */
  exact?: boolean;
}

export function Labelled({ v, hideUnit = false, exact = false }: LabelledProps) {
  const text = exact ? formatMinutesExact(v.value) : formatValue(v.value, v.unit);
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

/** A range of one labelled quantity, such as a legend bin: both bounds, the unit, and one chip. An open end is written out. */
export function LabelledRange({ lo, hi, label, unit }: { lo: number | null; hi: number | null; label: string; unit?: string }) {
  const u = unitText(unit);
  let text: string;
  if (lo === null && hi !== null) text = `below ${formatValue(hi, unit)}`;
  else if (lo !== null && hi === null) text = `${formatValue(lo, unit)} or more`;
  else text = `${formatValue(lo, unit)} to under ${formatValue(hi, unit)}`;
  return (
    <span className="labelled" data-label={label}>
      <span className="labelled-value">{text}</span>
      {u ? (
        <>
          {" "}
          <span className="labelled-unit">{u}</span>
        </>
      ) : null}{" "}
      <LabelChip label={label} />
    </span>
  );
}

/**
 * Tables carry the label once, in the column header: `ColumnHeader` shows the heading, the unit and the chip, and each
 * `CellValue` shows only its number. A cell whose value has a different label from its column keeps its own chip, so a
 * table never hides a label. Single-value displays (banner, headline, inspector, hover card) use `Labelled`.
 */
export function ColumnHeader({ children, label, unit }: { children: ReactNode; label: string | undefined; unit?: string }) {
  const u = unitText(unit);
  return (
    <span className="column-header" data-column-label={label}>
      <span>{children}</span>
      {u ? <span className="labelled-unit"> ({u})</span> : null}
      {label ? (
        <>
          {" "}
          <LabelChip label={label} />
        </>
      ) : null}
    </span>
  );
}

export function CellValue({ v, column, exact = false }: { v: LabelledValue; column: string | undefined; exact?: boolean }) {
  const undefinedValue = v.value === null;
  return (
    <span className="labelled cell-value" data-label={v.label}>
      <span className={undefinedValue ? "labelled-value labelled-undefined" : "labelled-value"}>{exact ? formatMinutesExact(v.value) : formatValue(v.value, v.unit)}</span>
      {v.label !== column ? (
        <>
          {" "}
          <LabelChip label={v.label} />
        </>
      ) : null}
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
