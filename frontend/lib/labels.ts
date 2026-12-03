/**
 * The six number labels (requirement 10.1, design 9 and 10). Every number on screen carries one, shown as a coloured
 * chip with its text, so the label never depends on colour alone. The colours here are the only definition: the chip
 * component and the contrast test both read them.
 */

export const LABEL_KEYS = [
  "observed",
  "modelled",
  "attributed_model",
  "attributed_data",
  "not_attributed",
  "residual",
] as const;

export type LabelKey = (typeof LABEL_KEYS)[number];

export interface LabelSpec {
  /** Text shown on the chip. */
  text: string;
  /** What the label means, for the legend and the chip's title. */
  description: string;
  /** Text and border colour of the chip. */
  colour: string;
}

export const LABELS: Record<LabelKey, LabelSpec> = {
  observed: {
    text: "observed",
    description: "Taken from BTS records or counted in them, including control-day values and the control band.",
    colour: "#5ee7f7",
  },
  modelled: {
    text: "modelled",
    description: "Produced by the simulation or a parameter of it: run totals, rates, queue lengths, thresholds.",
    colour: "#c4b5ff",
  },
  attributed_model: {
    text: "attributed (model)",
    description: "Excess the model attributes to the ground stop (M), and modelled delay components.",
    colour: "#ffa45c",
  },
  attributed_data: {
    text: "attributed (data)",
    description: "Excess the data attributes to the incident (D: incident day minus the control mean).",
    colour: "#6ee7b0",
  },
  not_attributed: {
    text: "not attributed",
    description: "Observed BTS cause minutes with no attribution (weather, carrier, security).",
    colour: "#c3ccda",
  },
  residual: {
    text: "residual",
    description: "Observed excess not reproduced by the model (R), the signed error (E) and the percentage error.",
    colour: "#ff9ccf",
  },
};

/**
 * Derived quantities: not one of the six labels, but a ratio of labelled values, with its own chip. M ÷ D sits in the
 * residual colour family because it is read against the residual: 1 − M ÷ D is the share not reproduced.
 */
export const DERIVED_LABELS = {
  m_over_d: {
    text: "M \u00f7 D",
    description: "share of observed excess reproduced by the model",
    colour: "#ffc4e1",
  },
} as const satisfies Record<string, LabelSpec>;

export type DerivedKey = keyof typeof DERIVED_LABELS;

/** The chip of a label or a derived quantity, or undefined for an unknown key. */
export function chipSpec(key: string): LabelSpec | undefined {
  if (isLabelKey(key)) return LABELS[key];
  return (DERIVED_LABELS as Record<string, LabelSpec>)[key];
}

/**
 * The label of a table column: the label its values carry. Taken from the data, never chosen by the view. A value whose
 * label differs from its column's keeps its own chip (see `CellValue`).
 */
export function columnLabelOf(values: ({ label: string } | null | undefined)[]): string | undefined {
  const counts = new Map<string, number>();
  for (const v of values) if (v) counts.set(v.label, (counts.get(v.label) ?? 0) + 1);
  let best: string | undefined;
  for (const [label, n] of counts) if (best === undefined || n > (counts.get(best) ?? 0)) best = label;
  return best;
}

/** Backgrounds the chips sit on. The contrast test checks every label colour against each. */
export const CHIP_BACKGROUND = "#0b1324";
export const SURFACES = {
  page: "#070b16",
  panel: "#0e1628",
  chip: CHIP_BACKGROUND,
} as const;

export function isLabelKey(value: unknown): value is LabelKey {
  return typeof value === "string" && (LABEL_KEYS as readonly string[]).includes(value);
}

// --- WCAG 2.x contrast -------------------------------------------------------------------------------------------

function channel(hex: string, offset: number): number {
  const c = parseInt(hex.slice(offset, offset + 2), 16) / 255;
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

export function relativeLuminance(hex: string): number {
  if (!/^#[0-9a-fA-F]{6}$/.test(hex)) throw new Error(`expected #rrggbb, got ${hex}`);
  return 0.2126 * channel(hex, 1) + 0.7152 * channel(hex, 3) + 0.0722 * channel(hex, 5);
}

export function contrastRatio(a: string, b: string): number {
  const [hi, lo] = [relativeLuminance(a), relativeLuminance(b)].sort((x, y) => y - x) as [number, number];
  return (hi + 0.05) / (lo + 0.05);
}

/** WCAG AA for normal-size text. */
export const AA_TEXT = 4.5;
