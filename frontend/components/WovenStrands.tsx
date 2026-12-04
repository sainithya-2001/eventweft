"use client";

/**
 * "Woven strands": the day as four lanes on one continuous UTC axis, the same axis rule as the Simulation & Validation
 * hero chart. Evidence is a dot per timeline claim (each a link to the claim), Flight data is hourly D, Model is hourly
 * M, Error is hourly R as small bars. The selected ground stop is a shaded band; the claims that state a candidate
 * order or lift time are stitched down through every lane with dashed lines.
 *
 * The figure measures its container and draws one SVG unit per CSS pixel, so text keeps its size and nothing needs a
 * minimum width from 360 to 1920 px. Numbers are not drawn in the SVG; they are in the tables under it, each column
 * with its label chip, and in the accessible name of the figure.
 */
import { useEffect, useRef, useState } from "react";

import { formatUtc, formatUtcTime } from "@/lib/format";
import { LABELS } from "@/lib/labels";
import type { HeroFigure } from "@/lib/hero";

const HOUR = 3_600_000;
const ms = (iso: string) => new Date(iso).getTime();

export function WovenStrands({ figure, label }: { figure: HeroFigure; label: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(960); // the server render; replaced by the measured width on the client
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => {
      const w = Math.round(el.getBoundingClientRect().width);
      if (w > 0) setWidth((old) => (old === w ? old : w));
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const narrow = width < 600;
  const left = narrow ? 6 : 116;
  const right = 8;
  const laneH = 40;
  const gap = narrow ? 24 : 12; // narrow: room for the lane name above each lane
  const top = narrow ? 18 : 6;
  const plotW = Math.max(40, width - left - right);
  const x = (t: number | string) => left + (((typeof t === "string" ? ms(t) : t) - figure.t0) / Math.max(1, figure.t1 - figure.t0)) * plotW;
  const lanes = ["Evidence", "Flight data", "Model", "Error"] as const;
  const laneTop = (i: number) => top + i * (laneH + gap);
  const height = laneTop(lanes.length) + 22;

  // One vertical scale for D, M and R, so the three lanes compare directly.
  const values = figure.hours.flatMap((h) => [h.D.value, h.M.value, h.R.value]).filter((v): v is number => v !== null);
  const hi = Math.max(1, ...values);
  const lo = Math.min(0, ...values);
  const yIn = (lane: number, v: number) => laneTop(lane) + laneH - ((v - lo) / (hi - lo)) * laneH;

  // A line per run of consecutive hours, so a missing hour is a gap, never zero. Each value sits mid-hour.
  const starts = new Set(figure.runStarts);
  const path = (lane: number, pick: (h: HeroFigure["hours"][number]) => number | null) => {
    let d = "";
    let pen = false;
    for (const h of figure.hours) {
      const v = pick(h);
      if (starts.has(h.hour)) pen = false;
      if (v === null) {
        pen = false;
        continue;
      }
      d += `${pen ? "L" : "M"}${x(ms(h.hour) + HOUR / 2).toFixed(1)},${yIn(lane, v).toFixed(1)} `;
      pen = true;
    }
    return d.trim();
  };

  // Evidence dots: stacked in rows so close claims do not cover each other.
  const rows: number[] = [];
  const dots = figure.events.map((e) => {
    const cx = x(e.time);
    let row = rows.findIndex((last) => cx - last >= 10);
    if (row < 0) {
      row = rows.length;
      rows.push(cx);
    } else rows[row] = cx;
    return { ...e, cx, cy: laneTop(0) + 8 + (row % 4) * 9 };
  });

  const span = (figure.t1 - figure.t0) / HOUR;
  const step = [3, 6, 12, 24].find((s) => (plotW / span) * s >= 46) ?? 24;
  const ticks: number[] = [];
  for (let t = Math.ceil(figure.t0 / (step * HOUR)) * step * HOUR; t <= figure.t1; t += step * HOUR) ticks.push(t);

  const preWindowX = Math.min(left + plotW, x(figure.windowStart));
  const bandX = x(figure.band.start);
  const bandW = Math.max(2, x(figure.band.end) - bandX);
  const barW = Math.max(1.5, (plotW / span) * 0.6);
  const zero = (lane: number) => yIn(lane, 0);
  const colour = { D: LABELS.attributed_data.colour, M: LABELS.attributed_model.colour, R: LABELS.residual.colour };

  return (
    <div className="strands" ref={ref}>
      <svg className="strands-canvas" viewBox={`0 0 ${width} ${height}`} role="group" aria-label={label} data-width={width}>
        <defs>
          <pattern id="strands-outside-model" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <line x1="0" y1="0" x2="0" y2="8" className="hatch" />
          </pattern>
        </defs>
        {/* the hours before the summary window: drawn, but outside the model */}
        {preWindowX > left ? (
          <rect data-region="before-window" x={left} y={laneTop(0) - 4} width={preWindowX - left} height={laneTop(lanes.length) - gap - laneTop(0) + 8} fill="url(#strands-outside-model)" className="outside-model">
            <title>{`Before the summary window (${formatUtcTime(figure.windowStart)}): outside the model`}</title>
          </rect>
        ) : null}
        <rect className="strands-band" data-band={`${figure.band.start}/${figure.band.end}`} x={bandX} y={laneTop(0) - 4} width={bandW} height={laneTop(lanes.length) - gap - laneTop(0) + 8}>
          <title>{`Selected ground stop ${formatUtcTime(figure.band.start)} to ${formatUtcTime(figure.band.end)}`}</title>
        </rect>
        {lanes.map((name, i) => (
          <g key={name} data-lane={name}>
            <line className="strands-lane-line" x1={left} x2={left + plotW} y1={laneTop(i) + laneH} y2={laneTop(i) + laneH} />
            <text className="strands-lane-name" x={narrow ? left : left - 10} y={narrow ? laneTop(i) - 6 : laneTop(i) + laneH / 2 + 4} textAnchor={narrow ? "start" : "end"}>
              {name}
            </text>
          </g>
        ))}
        {lo < 0 ? [1, 2, 3].map((i) => <line key={i} className="strands-zero" x1={left} x2={left + plotW} y1={zero(i)} y2={zero(i)} />) : null}
        <path className="strands-series" data-series="D" d={path(1, (h) => h.D.value)} style={{ stroke: colour.D }} />
        <path className="strands-series" data-series="M" d={path(2, (h) => h.M.value)} style={{ stroke: colour.M }} />
        <g data-series="R">
          {figure.hours.map((h) =>
            h.R.value === null ? null : (
              <rect key={h.hour} className="strands-bar" x={x(ms(h.hour) + HOUR / 2) - barW / 2} y={Math.min(zero(3), yIn(3, h.R.value))} width={barW}
                height={Math.max(0.5, Math.abs(yIn(3, h.R.value) - zero(3)))} style={{ fill: colour.R }} data-hour={h.hour} />
            ),
          )}
        </g>
        {figure.stitches.map((s) => (
          <line key={s.time} className="strands-stitch" data-stitch={s.time} x1={x(s.time)} x2={x(s.time)} y1={laneTop(0) - 2} y2={laneTop(lanes.length) - gap + 2}>
            <title>{`${s.claimIds.join(", ")} at ${formatUtcTime(s.time)}`}</title>
          </line>
        ))}
        {dots.map((d) => (
          <a key={d.id} href={d.href} data-claim={d.claimId} aria-label={`${d.claimId}: ${d.title}, ${formatUtc(d.time)}`}>
            <circle className="strands-dot" cx={d.cx} cy={d.cy} r={4} />
          </a>
        ))}
        <g className="strands-axis" aria-hidden="true">
          {ticks.map((t) => (
            <text key={t} className="strands-tick" x={x(t)} y={height - 6} textAnchor="middle">
              {new Date(t).toISOString().slice(11, 13)}Z
            </text>
          ))}
        </g>
      </svg>
    </div>
  );
}

