import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Labelled, LabelChip, LabelLegend, LabelledText } from "@/components/Labelled";
import { formatValue, UNDEFINED_TEXT } from "@/lib/format";
import { AA_TEXT, contrastRatio, DERIVED_LABELS, LABEL_KEYS, LABELS, relativeLuminance, SURFACES } from "@/lib/labels";

const CHIP_TEXT = {
  observed: "observed",
  modelled: "modelled",
  attributed_model: "attributed (model)",
  attributed_data: "attributed (data)",
  not_attributed: "not attributed",
  residual: "residual",
} as const;

describe("label chips", () => {
  it("defines exactly the six labels of requirement 10.1, with their chip text", () => {
    expect([...LABEL_KEYS]).toEqual(Object.keys(CHIP_TEXT));
    for (const key of LABEL_KEYS) expect(LABELS[key].text).toBe(CHIP_TEXT[key]);
  });

  it.each(LABEL_KEYS)("shows the %s label as text, not colour alone", (key) => {
    render(<LabelChip label={key} />);
    const chip = screen.getByText(CHIP_TEXT[key]);
    expect(chip).toHaveAttribute("data-label", key);
    expect(chip).toHaveAttribute("title", LABELS[key].description);
    expect(chip).toHaveStyle({ color: LABELS[key].colour });
  });

  it("gives every label its own colour", () => {
    const colours = LABEL_KEYS.map((k) => LABELS[k].colour.toLowerCase());
    expect(new Set(colours).size).toBe(LABEL_KEYS.length);
  });

  it.each(LABEL_KEYS)("meets WCAG AA contrast for the %s chip on every surface", (key) => {
    for (const surface of Object.values(SURFACES)) {
      expect(contrastRatio(LABELS[key].colour, surface)).toBeGreaterThanOrEqual(AA_TEXT);
    }
  });

  it("computes contrast as WCAG defines it", () => {
    expect(contrastRatio("#ffffff", "#000000")).toBeCloseTo(21, 5);
    expect(contrastRatio("#777777", "#ffffff")).toBeCloseTo(4.48, 2);
    expect(relativeLuminance("#000000")).toBe(0);
    expect(() => relativeLuminance("cyan")).toThrow();
  });

  it("has an M \u00f7 D chip in the residual colour family, with its meaning, readable on every surface", () => {
    render(<LabelChip label="m_over_d" />);
    const chip = screen.getByText("M \u00f7 D");
    expect(chip).toHaveAttribute("title", "share of observed excess reproduced by the model");
    expect(chip).toHaveStyle({ color: DERIVED_LABELS.m_over_d.colour });
    const hue = (hex: string) => {
      const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255) as [number, number, number];
      const max = Math.max(r, g, b);
      const min = Math.min(r, g, b);
      const d = max - min;
      const h = max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
      return (h * 60 + 360) % 360;
    };
    expect(Math.abs(hue(DERIVED_LABELS.m_over_d.colour) - hue(LABELS.residual.colour))).toBeLessThan(15);
    expect(DERIVED_LABELS.m_over_d.colour).not.toBe(LABELS.residual.colour);
    for (const surface of Object.values(SURFACES)) expect(contrastRatio(DERIVED_LABELS.m_over_d.colour, surface)).toBeGreaterThanOrEqual(AA_TEXT);
  });

  it("shows an unknown label as a visible warning instead of hiding it", () => {
    render(<LabelChip label="confirmed" />);
    expect(screen.getByText("unlabelled: confirmed")).toHaveAttribute("data-label", "unknown");
  });

  it("lists all six labels with their meaning in the legend", () => {
    render(<LabelLegend />);
    const legend = screen.getByLabelText("Number labels");
    for (const key of LABEL_KEYS) {
      expect(within(legend).getByText(CHIP_TEXT[key])).toBeInTheDocument();
      expect(within(legend).getByText(LABELS[key].description)).toBeInTheDocument();
    }
  });
});

describe("Labelled numbers", () => {
  it("renders the value, the unit and the chip together", () => {
    const { container } = render(<Labelled v={{ value: 620697.2, label: "attributed_model", unit: "minutes" }} />);
    const el = container.querySelector(".labelled")!;
    expect(el).toHaveAttribute("data-label", "attributed_model");
    expect(el).toHaveTextContent("620,697");
    expect(el).toHaveTextContent("min");
    expect(within(el as HTMLElement).getByText("attributed (model)")).toBeInTheDocument();
  });

  it("shows null as undefined, never 0, and keeps the label", () => {
    const { container } = render(<Labelled v={{ value: null, label: "residual", unit: "fraction (E / D)" }} />);
    expect(container).toHaveTextContent(UNDEFINED_TEXT);
    expect(container).not.toHaveTextContent("0");
    expect(screen.getByText("residual")).toBeInTheDocument();
  });

  it("labels a time that belongs to a labelled quantity", () => {
    render(<LabelledText label="attributed_data">2023-01-11 12:00Z</LabelledText>);
    expect(screen.getByText("attributed (data)")).toBeInTheDocument();
  });
});

describe("number formatting", () => {
  it("formats each unit in its precision, with a real minus sign", () => {
    expect(formatValue(-150990.55, "minutes")).toBe("\u2212150,991");
    expect(formatValue(39.658628841607566, "minutes per scheduled departure")).toBe("39.66");
    expect(formatValue(-0.19566275349064438, "fraction (E / D)")).toBe("\u221219.6%");
    expect(formatValue(326, "airports")).toBe("326");
    expect(formatValue(null, "minutes")).toBe(UNDEFINED_TEXT);
    expect(formatValue(Number.NaN, "minutes")).toBe(UNDEFINED_TEXT);
  });
});
