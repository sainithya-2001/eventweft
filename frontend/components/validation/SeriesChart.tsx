"use client";

/**
 * The hourly network series of D and M, with the control band, the summary window, the hours before it shaded as
 * outside the model, the ground-stop windows, and an optional overlay of another variant's M.
 *
 * Hover an hour, or focus the chart and use the arrow keys, to read every value of that hour through the label
 * component. The same values are in the text table under the chart.
 */
import { useState, type KeyboardEvent } from "react";

import { LabelChip, Labelled, LabelledRange } from "@/components/Labelled";
import { formatUtc, formatValue, unitText } from "@/lib/format";
import { LABELS } from "@/lib/labels";
import type { LabelledValue } from "@/lib/types";
import type { Lane, SeriesPoint } from "@/lib/validation";

const W = 1000;
const H = 400;
const M = { left: 78, right: 18, top: 24, bottom: 40 };
const LANE_H = 13;
const HOUR = 3_600_000;

interface Props {
  points: SeriesPoint[];
  lanes: Lane[];
  window: { start: string; end: string };
  overlayName: string | null;
  metricName: string;
}

function niceStep(span: number): number {
  const raw = span / 5;
  const p = 10 ** Math.floor(Math.log10(raw || 1));
  const m = raw / p;
  return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * p;
}

function linePath(points: SeriesPoint[], pick: (p: SeriesPoint) => LabelledValue | null, x: (i: number) => number, y: (v: number) => number): string {
  let d = "";
  let pen = false;
  points.forEach((p, i) => {
    const v = pick(p)?.value ?? null;
    if (v === null) {
      pen = false;
      return;
    }
    d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)} `;
    pen = true;
  });
  return d.trim();
}

function plain(v: LabelledValue | null): string {
  if (!v) return "none";
  return v.value === null ? "undefined" : `${formatValue(v.value, v.unit)} ${unitText(v.unit)}`.trim();
}

export function SeriesChart({ points, lanes, window, overlayName, metricName }: Props) {
  const [idx, setIdx] = useState<number | null>(null);
  const n = points.length;
  const h0 = n ? new Date(points[0]!.hour).getTime() : 0;
  const top = M.top + lanes.length * (LANE_H + 4) + 8;
  const plotW = W - M.left - M.right;
  const plotH = H - top - M.bottom;
  const step = plotW / Math.max(1, n);
  const x = (i: number) => M.left + (i + 0.5) * step;
  const xt = (iso: string) => M.left + ((new Date(iso).getTime() - h0) / HOUR) * step;

  const values = points.flatMap((p) => [p.D, p.M, p.overlayM, p.bandLo, p.bandHi].map((v) => v?.value ?? null)).filter((v): v is number => v !== null);
  const lo = Math.min(0, ...values);
  const hi = Math.max(0, ...values);
  const tick = niceStep(hi - lo || 1);
  const yMin = Math.floor(lo / tick) * tick;
  const yMax = Math.ceil(hi / tick) * tick;
  const y = (v: number) => top + plotH - ((v - yMin) / (yMax - yMin || 1)) * plotH;
  const ticks: number[] = [];
  for (let t = yMin; t <= yMax + tick / 2; t += tick) ticks.push(t);

  const band = points
    .map((p, i) => ({ i, lo: p.bandLo.value, hi: p.bandHi.value, d: p.D.value }))
    .filter((b) => b.lo !== null && b.hi !== null && b.d !== null);
  const bandPath = band.length
    ? `M${band.map((b) => `${x(b.i).toFixed(1)},${y(b.hi!).toFixed(1)}`).join(" L")} L${[...band].reverse().map((b) => `${x(b.i).toFixed(1)},${y(b.lo!).toFixed(1)}`).join(" L")} Z`
    : "";
  const wx0 = xt(window.start);
  const wx1 = xt(window.end);
  const p = idx === null ? null : points[idx] ?? null;
  const unit = points[0]?.D.unit;

  const onKey = (e: KeyboardEvent<SVGSVGElement>) => {
    if (!n) return;
    const first = Math.max(0, points.findIndex((q) => q.inWindow));
    const at = idx ?? first;
    const next = e.key === "ArrowRight" ? Math.min(n - 1, at + 1) : e.key === "ArrowLeft" ? Math.max(0, at - 1) : e.key === "Home" ? 0 : e.key === "End" ? n - 1 : null;
    if (next !== null) {
      e.preventDefault();
      setIdx(next);
    }
  };

  return (
    <div className="series-chart">
      <div className="canvas-wrap">
        <svg
          className="chart-canvas"
          viewBox={`0 0 ${W} ${H}`}
          role="group"
          tabIndex={0}
          aria-label={`Hourly ${metricName}: D, M and the control band by UTC hour. Use the left and right arrow keys to read each hour; the values are also in the table below.`}
          onKeyDown={onKey}
          onFocus={() => setIdx((i) => i ?? Math.max(0, points.findIndex((q) => q.inWindow)))}
          onBlur={() => setIdx(null)}
          onMouseLeave={() => setIdx(null)}
          style={{ minWidth: 760 }}
        >
          <defs>
            <pattern id="outside-model" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <line x1="0" y1="0" x2="0" y2="8" className="hatch" />
            </pattern>
          </defs>
          {/* the hours before the summary window: shown, but outside the model */}
          {wx0 > M.left ? (
            <g data-region="before-window">
              <rect x={M.left} y={top} width={wx0 - M.left} height={plotH} fill="url(#outside-model)" className="outside-model" />
              <text x={M.left + 6} y={top + 14} className="chart-note">before the summary window: outside the model</text>
            </g>
          ) : null}
          <g data-region="summary-window">
            <rect x={wx0} y={top} width={wx1 - wx0} height={plotH} className="summary-window" />
            <line x1={wx0} x2={wx1} y1={top - 4} y2={top - 4} className="window-bracket" />
            <text x={(wx0 + wx1) / 2} y={top - 8} textAnchor="middle" className="chart-note">
              summary window {formatUtc(window.start).slice(11)} to {formatUtc(window.end)}
            </text>
          </g>
          {/* ground-stop windows */}
          {lanes.map((l, i) => {
            const ly = M.top + i * (LANE_H + 4);
            return (
              <g key={`${l.variant}-${l.start}`} data-lane={l.variant} className={l.selected ? "lane lane-selected" : "lane lane-alternative"}>
                <rect x={xt(l.start)} y={ly} width={Math.max(2, xt(l.end) - xt(l.start))} height={LANE_H} />
                <text x={xt(l.end) + 6} y={ly + LANE_H - 3} className="chart-note">
                  {l.text}: {formatUtc(l.start).slice(11)} to {formatUtc(l.end).slice(11)}
                </text>
              </g>
            );
          })}
          {/* axes */}
          <g className="axis" aria-hidden="true">
            {ticks.map((t) => (
              <g key={t}>
                <line x1={M.left} x2={W - M.right} y1={y(t)} y2={y(t)} className={t === 0 ? "zero-line" : "grid-line"} />
                <text x={M.left - 8} y={y(t) + 4} textAnchor="end" className="tick">{formatValue(t, unit === "minutes" ? "minutes" : undefined)}</text>
              </g>
            ))}
            {points.map((q, i) =>
              i % 3 === 0 ? (
                <text key={q.hour} x={x(i)} y={H - M.bottom + 16} textAnchor="middle" className="tick">
                  {q.hour.slice(11, 13)}Z{q.hour.slice(11, 13) === "00" ? ` ${q.hour.slice(5, 10)}` : ""}
                </text>
              ) : null,
            )}
          </g>
          {bandPath ? <path d={bandPath} className="control-band" style={{ fill: LABELS.observed.colour }} data-series="band" /> : null}
          <path d={linePath(points, (q) => q.D, x, y)} className="series series-d" style={{ stroke: LABELS.attributed_data.colour }} data-series="D" />
          <path d={linePath(points, (q) => q.M, x, y)} className="series series-m" style={{ stroke: LABELS.attributed_model.colour }} data-series="M" />
          {overlayName ? <path d={linePath(points, (q) => q.overlayM, x, y)} className="series series-overlay" style={{ stroke: LABELS.attributed_model.colour }} data-series="overlay" /> : null}
          {p ? <line x1={x(idx!)} x2={x(idx!)} y1={top} y2={top + plotH} className="crosshair" /> : null}
          {points.map((q, i) => (
            <rect key={q.hour} x={M.left + i * step} y={top} width={step} height={plotH} className="hover-column" onMouseEnter={() => setIdx(i)} data-hour={q.hour} />
          ))}
        </svg>
        {p ? (
          <div className="hover-card chart-card" aria-hidden="true" data-chart-card={p.hour}
            style={{ left: `${(x(idx!) / W) * 100}%`, top: "12%", transform: `translate(${x(idx!) > W * 0.6 ? "-105%" : "5%"}, 0)` }}>
            <p className="hover-card-title">{formatUtc(p.hour)}{p.inWindow ? "" : " (outside the summary window)"}</p>
            <p><span className="hover-card-name">D</span> <Labelled v={p.D} /></p>
            <p><span className="hover-card-name">M, baseline</span> <Labelled v={p.M} /></p>
            {overlayName && p.overlayM ? <p><span className="hover-card-name">M, {overlayName}</span> <Labelled v={p.overlayM} /></p> : null}
            <p><span className="hover-card-name">Control band</span> <LabelledRange lo={p.bandLo.value} hi={p.bandHi.value} label={p.bandLo.label} unit={p.bandLo.unit} /></p>
            <p><span className="hover-card-name">Observed</span> <Labelled v={p.observed} /></p>
            <p><span className="hover-card-name">Control mean</span> <Labelled v={p.controlMean} /></p>
          </div>
        ) : null}
      </div>
      <p className="sr-only" aria-live="polite">
        {p
          ? `${formatUtc(p.hour)}${p.inWindow ? "" : ", outside the summary window"}: D ${plain(p.D)} (attributed (data)); M ${plain(p.M)} (attributed (model))` +
            (overlayName && p.overlayM ? `; M ${overlayName} ${plain(p.overlayM)} (attributed (model))` : "") +
            `; control band ${plain(p.bandLo)} to ${plain(p.bandHi)} (observed)`
          : ""}
      </p>
      <ul className="chart-legend">
        <li><span className="legend-line" style={{ background: LABELS.attributed_data.colour }} /> D: observed excess <LabelChip label="attributed_data" /></li>
        <li><span className="legend-line" style={{ background: LABELS.attributed_model.colour }} /> M: modelled excess, baseline <LabelChip label="attributed_model" /></li>
        {overlayName ? (
          <li><span className="legend-line legend-dashed" style={{ borderColor: LABELS.attributed_model.colour }} /> M: {overlayName} <LabelChip label="attributed_model" /></li>
        ) : null}
        <li><span className="legend-band" style={{ background: LABELS.observed.colour }} /> Control band: the control days&apos; spread around their mean <LabelChip label="observed" /></li>
        <li><span className="legend-hatch" /> Before the summary window: outside the model</li>
        <li><span className="legend-lane" /> Selected ground stop; <span className="legend-lane legend-lane-dashed" /> alternatives (dashed)</li>
      </ul>
    </div>
  );
}
