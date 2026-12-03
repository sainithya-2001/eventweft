"use client";

/**
 * The hourly network series of D and M, with the control band, the summary window, the hours before it shaded as
 * outside the model, the ground-stop windows, and an optional overlay of another variant's M.
 *
 * The x-axis is continuous UTC time: every hour has its real width, hours with no row in the record are drawn as a
 * gap (never as zero), and each hourly value sits at the middle of its hour. The only text inside the chart is the
 * axis ticks; the window and ground-stop names are in the legend under it.
 *
 * Hover an hour, or focus the chart and use the arrow keys, to read every value of that hour through the label
 * component. The same values are in the text table under the chart.
 */
import { useState, type KeyboardEvent } from "react";

import { LabelChip, Labelled, LabelledRange } from "@/components/Labelled";
import { formatUtc, formatUtcTime, formatValue, unitText } from "@/lib/format";
import { LABELS } from "@/lib/labels";
import type { LabelledValue } from "@/lib/types";
import { CHART, contiguousRuns, hourGaps, hourTicks, timeScale, type Lane, type SeriesPoint } from "@/lib/validation";

const HOUR = 3_600_000;
const { W, H, left, right, top: TOP, bottom, font } = CHART;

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

/** One sub-path per run of consecutive hours with a value, so a missing hour or an undefined value is a gap. */
function linePath(points: SeriesPoint[], pick: (p: SeriesPoint) => LabelledValue | null, x: (hour: string) => number, y: (v: number) => number): string {
  let d = "";
  for (const run of contiguousRuns(points)) {
    let pen = false;
    for (const p of run) {
      const v = pick(p)?.value ?? null;
      if (v === null) {
        pen = false;
        continue;
      }
      d += `${pen ? "L" : "M"}${x(p.hour).toFixed(1)},${y(v).toFixed(1)} `;
      pen = true;
    }
  }
  return d.trim();
}

function plain(v: LabelledValue | null): string {
  if (!v) return "none";
  return v.value === null ? "undefined" : `${formatValue(v.value, v.unit)} ${unitText(v.unit)}`.trim();
}

/** Each alternative window gets its own dash pattern, because they can share an edge. */
const altClass = (l: Lane) => `lane-alt-${l.variant.replace(/[^a-z0-9]+/gi, "-").toLowerCase()}`;

const span = (start: string, end: string) =>
  `${formatUtcTime(start)} to ${start.slice(0, 10) === end.slice(0, 10) ? formatUtcTime(end) : formatUtc(end)}`;

export function SeriesChart({ points, lanes, window, overlayName, metricName }: Props) {
  const [idx, setIdx] = useState<number | null>(null);
  const n = points.length;
  const scale = timeScale(points, window, lanes);
  const { x, hourX } = scale;
  const top = TOP;
  const plotH = H - top - bottom;
  const plotBottom = top + plotH;

  const values = points.flatMap((p) => [p.D, p.M, p.overlayM, p.bandLo, p.bandHi].map((v) => v?.value ?? null)).filter((v): v is number => v !== null);
  const lo = Math.min(0, ...values);
  const hi = Math.max(0, ...values);
  const tick = niceStep(hi - lo || 1);
  const yMin = Math.floor(lo / tick) * tick;
  const yMax = Math.ceil(hi / tick) * tick;
  const y = (v: number) => top + plotH - ((v - yMin) / (yMax - yMin || 1)) * plotH;
  const ticks: number[] = [];
  for (let t = yMin; t <= yMax + tick / 2; t += tick) ticks.push(t);

  const bandPath = contiguousRuns(points)
    .map((run) => run.filter((p) => p.bandLo.value !== null && p.bandHi.value !== null && p.D.value !== null))
    .filter((run) => run.length > 0)
    .map((run) => {
      const upper = run.map((p) => `${hourX(p.hour).toFixed(1)},${y(p.bandHi.value!).toFixed(1)}`);
      const lower = [...run].reverse().map((p) => `${hourX(p.hour).toFixed(1)},${y(p.bandLo.value!).toFixed(1)}`);
      return `M${upper.join(" L")} L${lower.join(" L")} Z`;
    })
    .join(" ");
  const gaps = hourGaps(points);
  const wx0 = x(window.start);
  const wx1 = x(window.end);
  const p = idx === null ? null : (points[idx] ?? null);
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
          aria-label={`Hourly ${metricName}: D, M and the control band on a continuous UTC time axis. Use the left and right arrow keys to read each hour; the values are also in the table below.`}
          onKeyDown={onKey}
          onFocus={() => setIdx((i) => i ?? Math.max(0, points.findIndex((q) => q.inWindow)))}
          onBlur={() => setIdx(null)}
          onMouseLeave={() => setIdx(null)}
          style={{ minWidth: 800 }}
          data-t0={new Date(scale.t0).toISOString()}
          data-t1={new Date(scale.t1).toISOString()}
        >
          <defs>
            <pattern id="outside-model" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <line x1="0" y1="0" x2="0" y2="8" className="hatch" />
            </pattern>
          </defs>
          {/* the hours before the summary window: shown, but outside the model */}
          {wx0 > left ? (
            <rect data-region="before-window" x={left} y={top} width={wx0 - left} height={plotH} fill="url(#outside-model)" className="outside-model">
              <title>Before the summary window: outside the model</title>
            </rect>
          ) : null}
          <g data-region="summary-window">
            <rect x={wx0} y={top} width={wx1 - wx0} height={plotH} className="summary-window">
              <title>{`Summary window ${span(window.start, window.end)}`}</title>
            </rect>
            <line x1={wx0} x2={wx0} y1={top} y2={plotBottom} className="window-edge" />
            <line x1={wx1} x2={wx1} y1={top} y2={plotBottom} className="window-edge" />
          </g>
          {gaps.map((g) => (
            <rect key={g.start} data-region="no-data" data-start={g.start} data-end={g.end} x={x(g.start)} y={top} width={x(g.end) - x(g.start)} height={plotH} className="no-data">
              <title>{`No hourly row in the record, ${span(g.start, g.end)}: drawn as a gap, not as zero`}</title>
            </rect>
          ))}
          {/* ground-stop windows inside the plot: the selected one shaded, the alternatives as dashed outlines */}
          {lanes.map((l) => (
            <rect
              key={`${l.variant}-${l.start}`}
              data-lane={l.variant}
              data-start={l.start}
              data-end={l.end}
              className={`lane ${l.selected ? "lane-selected" : `lane-alternative ${altClass(l)}`}`}
              x={x(l.start)}
              y={top}
              width={Math.max(2, x(l.end) - x(l.start))}
              height={plotH}
            >
              <title>{`${l.text}: ${span(l.start, l.end)}`}</title>
            </rect>
          ))}
          {/* axes */}
          <g className="axis" aria-hidden="true">
            {ticks.map((t) => (
              <g key={t}>
                <line x1={left} x2={W - right} y1={y(t)} y2={y(t)} className={t === 0 ? "zero-line" : "grid-line"} />
                <text x={left - 8} y={y(t) + font * 0.35} textAnchor="end" fontSize={font} className="tick" data-tick-y={t}>
                  {formatValue(t, unit === "minutes" ? "minutes" : undefined)}
                </text>
              </g>
            ))}
            {hourTicks(scale).map((t) => (
              <g key={t}>
                <line x1={x(t)} x2={x(t)} y1={plotBottom} y2={plotBottom + 5} className="zero-line" />
                <text x={x(t)} y={plotBottom + 22} textAnchor="middle" fontSize={font} className="tick" data-tick={t}>
                  {t.slice(11, 13)}Z
                </text>
                {t.slice(11, 13) === "00" ? (
                  <text x={x(t)} y={plotBottom + 22 + font * 1.2} textAnchor="middle" fontSize={font} className="tick" data-tick-date={t}>
                    {t.slice(5, 10)}
                  </text>
                ) : null}
              </g>
            ))}
          </g>
          {bandPath ? <path d={bandPath} className="control-band" style={{ fill: LABELS.observed.colour }} data-series="band" /> : null}
          <path d={linePath(points, (q) => q.D, hourX, y)} className="series series-d" style={{ stroke: LABELS.attributed_data.colour }} data-series="D" />
          <path d={linePath(points, (q) => q.M, hourX, y)} className="series series-m" style={{ stroke: LABELS.attributed_model.colour }} data-series="M" />
          {overlayName ? <path d={linePath(points, (q) => q.overlayM, hourX, y)} className="series series-overlay" style={{ stroke: LABELS.attributed_model.colour }} data-series="overlay" /> : null}
          {p ? <line x1={hourX(p.hour)} x2={hourX(p.hour)} y1={top} y2={plotBottom} className="crosshair" /> : null}
          {points.map((q, i) => (
            <rect key={q.hour} x={x(q.hour)} y={top} width={x(new Date(q.hour).getTime() + HOUR) - x(q.hour)} height={plotH} className="hover-column" onMouseEnter={() => setIdx(i)} data-hour={q.hour} />
          ))}
        </svg>
        {p ? (
          <div className="hover-card chart-card" aria-hidden="true" data-chart-card={p.hour}
            style={{ left: `${(hourX(p.hour) / W) * 100}%`, top: "12%", transform: `translate(${hourX(p.hour) > W * 0.6 ? "-105%" : "5%"}, 0)` }}>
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
      </ul>
      <ul className="chart-legend chart-legend-windows" aria-label="Windows on the time axis">
        <li data-legend="summary-window"><span className="legend-window" /> Summary window: {span(window.start, window.end)}</li>
        {wx0 > left ? <li data-legend="before-window"><span className="legend-hatch" /> Before the summary window: outside the model</li> : null}
        {gaps.map((g) => (
          <li key={g.start} data-legend="no-data"><span className="legend-gap" /> No hourly row in the record: {span(g.start, g.end)}, drawn as a gap, not as zero</li>
        ))}
        {lanes.map((l) => (
          <li key={`${l.variant}-${l.start}`} data-legend-lane={l.variant}>
            <span className={l.selected ? "legend-lane" : `legend-lane legend-lane-dashed ${altClass(l)}`} /> {l.text}: {span(l.start, l.end)}
          </li>
        ))}
      </ul>
    </div>
  );
}
