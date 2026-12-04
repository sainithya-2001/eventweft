/**
 * Simulation & Validation (requirements 8, 9, 10.3, 11.5 and 11.6; design 8 and 10.4).
 *
 * Every number goes through the label component: on itself in single-value displays, once per column in tables.
 * E, R and the percentage error sit beside D and M in the same type; a recovery that did not happen is written out.
 */
import Link from "next/link";
import { Fragment, type ReactNode } from "react";

import { PeakRow, RecoveryRow } from "@/components/HourRows";
import { CellValue, ColumnHeader, LabelChip } from "@/components/Labelled";
import { ArtifactsMissing, Result } from "@/components/Notice";
import { SeriesChart } from "@/components/validation/SeriesChart";
import { StoredVerification } from "@/components/validation/StoredVerification";
import { VerifyButton } from "@/components/validation/VerifyButton";
import { WhatIfPanel } from "@/components/validation/WhatIfPanel";
import { whatIfOf } from "@/lib/whatif";
import type { ApiResult } from "@/lib/api";
import { formatLongDate, formatUtc, formatUtcTime } from "@/lib/format";
import { columnLabelOf } from "@/lib/labels";
import type { Incident, LabelledValue, Source, ValidationList } from "@/lib/types";
import {
  groundStopLanes,
  groupOf,
  hourGaps,
  hrefWith,
  NORM,
  parseInline,
  parseMarkdown,
  RAW,
  seriesOf,
  type Detail,
  type Fields,
  type LimitationsDoc,
  type Metrics,
  type Panels,
  type RunRecord,
  type SeriesPoint,
  type States,
  type ValidationPageData,
  type ValidationParams,
  type VerifyResult,
} from "@/lib/validation";

const COHORTS = ["scheduled", "cancelled", "operated", "diverted", "missing", "eligible"] as const;
const COMPONENTS = ["pre_t0_backlog", "rotation_wait", "outage_hold", "capacity_queue"] as const;
const CAUSES = ["CarrierDelay", "WeatherDelay", "SecurityDelay", "NASDelay", "LateAircraftDelay"] as const;
const TREATMENT_TEXT = { included: "All flights", excluded: "Excluding position-unknown" } as const;
const METRIC_TEXT = { total: "Total minutes", per_departure: "Per scheduled departure" } as const;
const STATE_COLOURS: Record<string, string> = { operational: "#2f8fb3", disrupted: "#a83a86", recovering: "#c4b5ff", restored: "#6ee7b0" };

function Toggle<T extends string>({ label, options, current, href }: { label: string; options: Record<T, string>; current: T; href: (v: T) => string }) {
  return (
    <div className="toggle" role="group" aria-label={label}>
      {(Object.keys(options) as T[]).map((k) => (
        <Link key={k} className="toggle-button" aria-current={current === k ? "true" : undefined} href={href(k)}>
          {options[k]}
        </Link>
      ))}
    </div>
  );
}

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section className="panel" id={id} aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`}>{title}</h2>
      {children}
    </section>
  );
}

// --- hero chart ---------------------------------------------------------------------------------------------------

function SeriesTable({ points, overlayName }: { points: SeriesPoint[]; overlayName: string | null }) {
  type Col = { text: string; pick: (p: SeriesPoint) => LabelledValue | null };
  const cols: Col[] = [
    { text: "Observed", pick: (p) => p.observed },
    { text: "Control mean", pick: (p) => p.controlMean },
    { text: "Control min", pick: (p) => p.controlMin },
    { text: "Control max", pick: (p) => p.controlMax },
    { text: "D", pick: (p) => p.D },
    { text: "M, baseline", pick: (p) => p.M },
    ...(overlayName ? [{ text: `M, ${overlayName}`, pick: (p: SeriesPoint) => p.overlayM }] : []),
  ];
  const labels = cols.map((c) => columnLabelOf(points.map(c.pick)));
  const unit = points[0]?.D.unit;
  const gapBefore = new Map(hourGaps(points).map((g) => [g.end, g]));
  return (
    <details className="text-alternative">
      <summary>The hourly series as a table</summary>
      <div className="table-scroll">
        <table className="series-table">
          <thead>
            <tr>
              <th scope="col">Hour (UTC)</th>
              <th scope="col">Summary window</th>
              {cols.map((c, i) => (
                <th scope="col" key={c.text}>
                  <ColumnHeader label={labels[i]} unit={unit}>{c.text}</ColumnHeader>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {points.map((p) => {
              const gap = gapBefore.get(p.hour);
              return (
                <Fragment key={p.hour}>
                  {gap ? (
                    <tr data-series-gap={gap.start}>
                      <th scope="row">{formatUtc(gap.start)} to {formatUtcTime(p.hour)}</th>
                      <td colSpan={cols.length + 1} className="muted">No hourly row in the record; drawn as a gap, not as zero.</td>
                    </tr>
                  ) : null}
                  <tr data-series-row={p.hour}>
                    <th scope="row">{formatUtc(p.hour)}</th>
                    <td>{p.inWindow ? "inside" : "outside"}</td>
                    {cols.map((c, i) => {
                      const v = c.pick(p);
                      return <td key={c.text}>{v ? <CellValue v={v} column={labels[i]} /> : null}</td>;
                    })}
                  </tr>
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
    </details>
  );
}

function Hero({ params, baseline, selected, list }: { params: ValidationParams; baseline: Detail; selected: Detail; list: ValidationList }) {
  const overlay = selected.variant !== "baseline" ? selected : null;
  const points = seriesOf(baseline, overlay, params);
  return (
    <>
      <div className="network-controls">
        <Toggle label="Metric" options={METRIC_TEXT} current={params.metric} href={(metric) => hrefWith(params, { metric })} />
        <Toggle label="Flights" options={TREATMENT_TEXT} current={params.flights} href={(flights) => hrefWith(params, { flights })} />
        <div className="toggle" role="group" aria-label="Variant">
          {list.records.map((r) => (
            <Link key={r.record_id} className="toggle-button" aria-current={params.variant === r.variant ? "true" : undefined} href={hrefWith(params, { variant: r.variant })}>
              {r.variant === "baseline" ? "Baseline only" : `Overlay ${r.variant}`}
            </Link>
          ))}
        </div>
      </div>
      <SeriesChart
        points={points}
        lanes={groundStopLanes(list.records)}
        window={baseline.summary_window_utc}
        overlayName={overlay ? overlay.variant : null}
        metricName={params.metric === "total" ? "total excess departure delay minutes" : "excess departure delay minutes per scheduled departure"}
      />
      <SeriesTable points={points} overlayName={overlay ? overlay.variant : null} />
    </>
  );
}

// --- totals -----------------------------------------------------------------------------------------------------------

const TOTAL_FIELDS: { key: Fields; text: string }[] = [
  { key: "observed", text: "Observed" },
  { key: "control_mean", text: "Control mean" },
  { key: "D", text: "D" },
  { key: "M", text: "M" },
  { key: "E", text: "E = M − D" },
  { key: "R", text: "R = D − M (not reproduced)" },
  { key: "percentage_error", text: "Percentage error" },
];

function CountsTable({ counts }: { counts: Metrics["counts"] }) {
  const rows: [string, Record<string, LabelledValue>][] = [["Jan 11", counts.incident], ...Object.entries(counts.controls ?? {})];
  const labels = COHORTS.map((c) => columnLabelOf(rows.map(([, r]) => r[c])));
  const removed = counts.removed_by_position_variant;
  const removedLabel = removed ? columnLabelOf([removed.incident, ...Object.values(removed.controls)]) : undefined;
  return (
    <div className="table-scroll">
    <table className="counts-table" data-counts="window">
      <caption>The six cohort counts over the summary window, beside the totals they belong to.</caption>
      <thead>
        <tr>
          <th scope="col">Day</th>
          {COHORTS.map((c, i) => (
            <th scope="col" key={c}><ColumnHeader label={labels[i]} unit="flights">{c}</ColumnHeader></th>
          ))}
          {removed ? <th scope="col"><ColumnHeader label={removedLabel} unit="flights">removed (position unknown)</ColumnHeader></th> : null}
        </tr>
      </thead>
      <tbody>
        {rows.map(([day, r]) => (
          <tr key={day} data-counts-row={day}>
            <th scope="row">{day === "Jan 11" ? "Jan 11 (incident)" : day}</th>
            {COHORTS.map((c, i) => (
              <td key={c}>{r[c] ? <CellValue v={r[c]} column={labels[i]} /> : null}</td>
            ))}
            {removed ? (
              <td>
                <CellValue v={day === "Jan 11" ? removed.incident : (removed.controls[day] ?? { value: null, label: removedLabel ?? "observed" })} column={removedLabel} />
              </td>
            ) : null}
          </tr>
        ))}
      </tbody>
    </table>
    </div>
  );
}

function Totals({ detail, params }: { detail: Detail; params: ValidationParams }) {
  const block = detail.positions[params.flights];
  const totals = block.network_window_totals;
  const groups = [
    { key: RAW, text: "total excess departure delay minutes (min)" },
    { key: NORM, text: "excess departure delay minutes per scheduled departure (min / scheduled departure)" },
  ] as const;
  const labels = TOTAL_FIELDS.map((f) => columnLabelOf(groups.map((g) => totals[g.key][f.key])));
  return (
    <>
      <p className="muted small">
        Variant <strong>{detail.variant}</strong>
        {detail.description ? `: ${detail.description}` : ""}. {TREATMENT_TEXT[params.flights]}. Summary window {formatUtc(detail.summary_window_utc.start)} to{" "}
        {formatUtc(detail.summary_window_utc.end)}.
      </p>
      <div className="table-scroll">
        <table className="totals-table" data-totals={detail.variant}>
          <thead>
            <tr>
              <th scope="col">Metric</th>
              {TOTAL_FIELDS.map((f, i) => (
                <th scope="col" key={f.key}><ColumnHeader label={labels[i]}>{f.text}</ColumnHeader></th>
              ))}
            </tr>
          </thead>
          <tbody>
            {groups.map((g) => (
              <tr key={g.key} data-totals-row={g.key}>
                <th scope="row">{g.text}</th>
                {TOTAL_FIELDS.map((f, i) => (
                  <td key={f.key}><CellValue v={totals[g.key][f.key]} column={labels[i]} /></td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <PeakRow hours={block.peak_hour_utc} />
      <RecoveryRow hours={block.recovery_hour_utc} />
      <CountsTable counts={totals.counts} />
    </>
  );
}

// --- airport states -------------------------------------------------------------------------------------------------

function StateStrip({ title, states }: { title: string; states: States }) {
  const a = states.airports[0];
  if (!a || a.samples.length === 0) return <p className="muted">No states for this airport.</p>;
  const W = 1000;
  const H = 130;
  const left = 10;
  const right = 10;
  const t0 = new Date(a.samples[0]!.time_utc).getTime();
  const t1 = new Date(a.samples.at(-1)!.time_utc).getTime();
  const span = Math.max(1, t1 - t0);
  const x = (iso: string) => left + ((new Date(iso).getTime() - t0) / span) * (W - left - right);
  const maxQ = Math.max(1, ...a.samples.map((s) => s.queue_length.value ?? 0));
  const qy = (v: number) => 90 - (v / maxQ) * 70;
  const segments: { state: string; start: string; end: string }[] = [];
  for (const s of a.samples) {
    const last = segments.at(-1);
    if (last && last.state === s.state) last.end = s.time_utc;
    else segments.push({ state: s.state, start: s.time_utc, end: s.time_utc });
  }
  const queue = a.samples.map((s, i) => `${i ? "L" : "M"}${x(s.time_utc).toFixed(1)},${qy(s.queue_length.value ?? 0).toFixed(1)}`).join(" ");
  const qLabel = columnLabelOf(a.samples.map((s) => s.queue_length));
  const transitions = a.samples.filter((s, i) => i === 0 || a.samples[i - 1]!.state !== s.state);
  return (
    <figure className="state-figure" data-states={title}>
      <figcaption>
        <strong>{title}</strong> <span className="muted small">run <code>{states.run_id.slice(0, 8)}</code>, from T0 {formatUtc(states.t0_utc)}</span>
      </figcaption>
      <div className="canvas-wrap">
        <svg className="chart-canvas" viewBox={`0 0 ${W} ${H}`} style={{ minWidth: 640 }} role="img"
          aria-label={`${a.airport} ${title}: states ${segments.map((s) => `${s.state} from ${formatUtcTime(s.start)}`).join(", ")}; the highest queue is ${maxQ} flights (modelled). The transitions are in the table below.`}>
          <path d={queue} className="queue-line" />
          <text x={left} y={16} className="chart-note">queue length (modelled), highest {maxQ} flights</text>
          {segments.map((s) => (
            <rect key={s.start} x={x(s.start)} y={100} width={Math.max(2, x(s.end) - x(s.start) + 2)} height={16} style={{ fill: STATE_COLOURS[s.state] ?? "#4b5368" }} data-state={s.state}>
              <title>{`${s.state} from ${formatUtc(s.start)} to ${formatUtc(s.end)}`}</title>
            </rect>
          ))}
        </svg>
      </div>
      <details className="text-alternative">
        <summary>State transitions as a table</summary>
        <div className="table-scroll">
        <table className="states-table">
          <thead>
            <tr>
              <th scope="col">Time (UTC)</th>
              <th scope="col">State</th>
              <th scope="col"><ColumnHeader label={qLabel} unit="flights">Queue length</ColumnHeader></th>
            </tr>
          </thead>
          <tbody>
            {transitions.map((s) => (
              <tr key={s.time_utc} data-transition={s.state}>
                <th scope="row">{formatUtc(s.time_utc)}</th>
                <td>{s.state}</td>
                <td><CellValue v={s.queue_length} column={qLabel} /></td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      </details>
      <p className="muted small">
        Recovery (no active stop and an empty queue): {a.recovery_times_utc.length ? a.recovery_times_utc.map((t) => (t ? formatUtc(t) : "not reached")).join(", ") : "no stop in this run"}.
      </p>
    </figure>
  );
}

function AirportSelect({ params, airports }: { params: ValidationParams; airports: string[] }) {
  return (
    <form className="threshold" action="/validation#states" method="get">
      {(["variant", "metric", "flights"] as const).map((k) =>
        params[k] !== ({ variant: "baseline", metric: "total", flights: "included" } as const)[k] ? <input key={k} type="hidden" name={k} value={params[k]} /> : null,
      )}
      <label>
        Airport{" "}
        <select name="airport" defaultValue={params.airport}>
          {airports.map((a) => (
            <option key={a} value={a}>{a}</option>
          ))}
        </select>
      </label>{" "}
      <button type="submit">Show</button>
    </form>
  );
}

function StatesSection({ data, params, airports }: { data: ValidationPageData; params: ValidationParams; airports: string[] }) {
  return (
    <>
      <AirportSelect params={params} airports={airports} />
      <ul className="state-legend">
        {Object.entries(STATE_COLOURS).map(([state, colour]) => (
          <li key={state}><span className="swatch" style={{ backgroundColor: colour }} aria-hidden="true" /> {state}</li>
        ))}
      </ul>
      {data.states ? (
        <>
          <Result result={data.states.outage} ok={(s) => <StateStrip title="Ground-stop run" states={s} />} />
          <Result result={data.states.noOutage} ok={(s) => <StateStrip title="No-ground-stop run" states={s} />} />
        </>
      ) : (
        <p className="muted">No runs to show states for.</p>
      )}
    </>
  );
}

// --- control days ---------------------------------------------------------------------------------------------------

function ControlDays({ detail, sources }: { detail: Detail; sources: Source[] }) {
  const byId = new Map(sources.map((s) => [s.id, s]));
  return (
    <div className="table-scroll">
    <table className="decisions-table">
      <thead>
        <tr>
          <th scope="col">Candidate day</th>
          <th scope="col">Decision</th>
          <th scope="col">In the control mean</th>
          <th scope="col">Reason</th>
          <th scope="col">Source</th>
        </tr>
      </thead>
      <tbody>
        {detail.control_days.decisions.map((d) => {
          const source = d.source_id ? byId.get(d.source_id) : undefined;
          return (
            <tr key={d.day} data-decision={d.day} className={`decision-${d.decision}`}>
              <th scope="row">{formatLongDate(d.day)}</th>
              <td><span className={`decision decision-tag-${d.decision}`}>{d.decision}</span></td>
              <td>{detail.control_days.used.includes(d.day) ? (d.decision === "flagged" ? "yes, marked" : "yes") : "no"}</td>
              <td>{d.reason}</td>
              <td>
                {source ? (
                  <a href={source.url} target="_blank" rel="noopener noreferrer">{source.title}</a>
                ) : d.source_id ? (
                  <code>{d.source_id}</code>
                ) : (
                  <span className="muted">none needed</span>
                )}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
    </div>
  );
}

// --- the two mechanism panels -----------------------------------------------------------------------------------------

function toMinutes(v: LabelledValue): LabelledValue {
  return v.unit === "seconds" ? { ...v, value: v.value === null ? null : v.value / 60, unit: "minutes" } : v;
}

function Mechanism({ panels }: { panels: Panels }) {
  const o = panels.observed;
  const m = panels.modelled;
  const oTotals = CAUSES.map((c) => ({ c, v: o.network_window_totals[c]! }));
  const oCols = ["incident", "control_mean", "difference"] as const;
  const oLabels = oCols.map((k) => columnLabelOf(oTotals.map((t) => t.v[k])));
  const causeLabels = CAUSES.map((c) => columnLabelOf(o.rows.map((r) => r.causes[c]?.difference)));
  const mCols = ["baseline", "outage", "m"] as const;
  const mLabels = mCols.map((k) => columnLabelOf(COMPONENTS.map((c) => m.network_window_totals[c]![k])));
  const compLabels = COMPONENTS.map((c) => columnLabelOf(m.rows.map((r) => r.m[c])));
  return (
    <>
      <p className="muted">{panels.note}</p>
      <div className="mechanism">
        <article className="mechanism-panel" data-panel="observed" aria-labelledby="observed-title">
          <h3 id="observed-title">{o.title}</h3>
          <p className="small"><LabelChip label="observed" /> arrival side: {o.airport_side}.</p>
          <ul className="small">{o.notes.map((n) => <li key={n}>{n}</li>)}</ul>
          <h4>Network, over the summary window</h4>
          <div className="table-scroll">
          <table className="panel-table">
            <thead>
              <tr>
                <th scope="col">Cause</th>
                {oCols.map((k, i) => (
                  <th scope="col" key={k}><ColumnHeader label={oLabels[i]} unit="minutes">{k === "control_mean" ? "control mean" : k === "difference" ? "Jan 11 − control mean" : "Jan 11"}</ColumnHeader></th>
                ))}
              </tr>
            </thead>
            <tbody>
              {oTotals.map(({ c, v }) => (
                <tr key={c} data-cause={c}>
                  <th scope="row">{c}{o.not_attributed.includes(c) ? <span className="block muted small">not attributed</span> : null}</th>
                  {oCols.map((k, i) => <td key={k}><CellValue v={v[k]} column={oLabels[i]} /></td>)}
                </tr>
              ))}
            </tbody>
          </table>
          </div>
          <h4>{panels.airport} by actual arrival hour (Jan 11 − control mean)</h4>
          {o.rows.length ? (
            <div className="table-scroll">
              <table className="panel-table">
                <thead>
                  <tr>
                    <th scope="col">Hour (UTC)</th>
                    {CAUSES.map((c, i) => <th scope="col" key={c}><ColumnHeader label={causeLabels[i]} unit="minutes">{c}</ColumnHeader></th>)}
                  </tr>
                </thead>
                <tbody>
                  {o.rows.map((r) => (
                    <tr key={r.hour_utc}>
                      <th scope="row">{formatUtc(r.hour_utc)}</th>
                      {CAUSES.map((c, i) => <td key={c}>{r.causes[c] ? <CellValue v={r.causes[c].difference} column={causeLabels[i]} /> : null}</td>)}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="muted small">No cause minutes recorded for arrivals at {panels.airport}.</p>
          )}
        </article>
        <article className="mechanism-panel" data-panel="modelled" aria-labelledby="modelled-title">
          <h3 id="modelled-title">{m.title}</h3>
          <p className="small"><LabelChip label="modelled" /> departure side: {m.airport_side}. {m.note}</p>
          <h4>Network, over the summary window</h4>
          <div className="table-scroll">
          <table className="panel-table">
            <thead>
              <tr>
                <th scope="col">Component</th>
                {mCols.map((k, i) => (
                  <th scope="col" key={k}><ColumnHeader label={mLabels[i]} unit="minutes">{k === "m" ? "M (ground stop − no ground stop)" : k === "outage" ? "ground-stop run" : "no-ground-stop run"}</ColumnHeader></th>
                ))}
              </tr>
            </thead>
            <tbody>
              {COMPONENTS.map((c) => (
                <tr key={c} data-component={c}>
                  <th scope="row">{c.replace(/_/g, " ")}</th>
                  {mCols.map((k, i) => <td key={k}><CellValue v={toMinutes(m.network_window_totals[c]![k])} column={mLabels[i]} /></td>)}
                </tr>
              ))}
            </tbody>
          </table>
          </div>
          <h4>{panels.airport} by scheduled departure hour (M)</h4>
          {m.rows.length ? (
            <div className="table-scroll">
              <table className="panel-table">
                <thead>
                  <tr>
                    <th scope="col">Hour (UTC)</th>
                    {COMPONENTS.map((c, i) => <th scope="col" key={c}><ColumnHeader label={compLabels[i]} unit="minutes">{c.replace(/_/g, " ")}</ColumnHeader></th>)}
                  </tr>
                </thead>
                <tbody>
                  {m.rows.map((r) => (
                    <tr key={r.hour_utc}>
                      <th scope="row">{formatUtc(r.hour_utc)}</th>
                      {COMPONENTS.map((c, i) => <td key={c}><CellValue v={toMinutes(r.m[c]!)} column={compLabels[i]} /></td>)}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="muted small">No modelled delay components at {panels.airport}.</p>
          )}
        </article>
      </div>
    </>
  );
}

// --- run records -------------------------------------------------------------------------------------------------------

type Verify = (runId: string) => Promise<ApiResult<VerifyResult>>;

function RunRecords({ runs, verify, stored }: { runs: ApiResult<RunRecord>[]; verify?: Verify; stored: ValidationPageData["stored"] }) {
  const ok = runs.filter((r): r is { kind: "ok"; data: RunRecord } => r.kind === "ok").map((r) => r.data);
  const failed = runs.filter((r) => r.kind !== "ok");
  const missing = ok.find((r) => !r.results.present);
  const hashes = ok.map((r) => JSON.stringify(r.dataset_sha256s));
  const shared = ok.length > 0 && hashes.every((h) => h === hashes[0]);
  const fileLabel = columnLabelOf(ok.map((r) => r.dataset_files));
  return (
    <>
      {missing?.artifacts_note ? <ArtifactsMissing detail={missing.artifacts_note} path={`/runs/${missing.id}`} /> : null}
      {failed.map((f, i) => (
        <Result key={i} result={f} ok={() => null} />
      ))}
      <div className="table-scroll">
        <table className="runs-table">
          <thead>
            <tr>
              <th scope="col">Run</th>
              <th scope="col">Variant, role</th>
              <th scope="col">Engine</th>
              <th scope="col">Config SHA-256</th>
              <th scope="col"><ColumnHeader label={fileLabel} unit="files">Datasets</ColumnHeader></th>
              <th scope="col">Seed</th>
              <th scope="col">Result SHA-256</th>
              <th scope="col">{stored ? "Verification (stored)" : "Re-run and verify"}</th>
            </tr>
          </thead>
          <tbody>
            {ok.map((r) => (
              <tr key={r.id} data-run={r.id}>
                <th scope="row">
                  <code>{r.id.slice(0, 8)}</code> <span className="block muted small">{r.scenario.name ?? r.scenario.id} · {r.source}</span>
                </th>
                <td>{r.variant ?? "live"}{r.role ? `, ${r.role.replace("_", "-")}` : ""}</td>
                <td><code>{r.engine_version}</code></td>
                <td><code title={r.config_sha256 ?? undefined}>{r.config_sha256 ? `${r.config_sha256.slice(0, 12)}…` : "none"}</code></td>
                <td><CellValue v={r.dataset_files} column={fileLabel} /></td>
                <td>{r.seed === null ? "none (deterministic)" : String(r.seed)}</td>
                <td><code title={r.results.sha256 ?? undefined}>{r.results.sha256 ? `${r.results.sha256.slice(0, 12)}…` : "not recorded"}</code></td>
                <td>
                  {!r.results.present ? (
                    <span className="muted small">run artifacts not present</span>
                  ) : stored ? (
                    <StoredVerification runId={r.id} result={stored[r.id] ?? null} />
                  ) : verify ? (
                    <VerifyButton runId={r.id} verify={verify} />
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {ok.length ? (
        <details className="text-alternative">
          <summary>{shared ? `Dataset SHA-256s (the same for all ${ok.length} runs)` : "Dataset SHA-256s per run"}</summary>
          {(shared ? [ok[0]!] : ok).map((r) => (
            <div key={r.id}>
              {shared ? null : <h4><code>{r.id.slice(0, 8)}</code></h4>}
              <ul className="hash-list">
                {Object.entries(r.dataset_sha256s).map(([name, sha]) => (
                  <li key={name}><code>{name}</code> <code className="muted">{sha}</code></li>
                ))}
              </ul>
            </div>
          ))}
        </details>
      ) : null}
    </>
  );
}

// --- limitations ------------------------------------------------------------------------------------------------------

function InlineText({ text }: { text: string }) {
  return (
    <>
      {parseInline(text).map((p, i) => (p.kind === "bold" ? <strong key={i}>{p.text}</strong> : p.kind === "code" ? <code key={i}>{p.text}</code> : <span key={i}>{p.text}</span>))}
    </>
  );
}

function LimitationsDocView({ doc }: { doc: LimitationsDoc }) {
  const blocks = parseMarkdown(doc.markdown).filter((b) => !(b.kind === "heading" && b.level === 1));
  const out: ReactNode[] = [];
  let items: string[] = [];
  const flush = () => {
    if (items.length) out.push(<ul key={`ul-${out.length}`}>{items.map((t, i) => <li key={i}><InlineText text={t} /></li>)}</ul>);
    items = [];
  };
  for (const b of blocks) {
    if (b.kind === "item") items.push(b.text);
    else {
      flush();
      out.push(b.kind === "heading" ? <h3 key={`h-${out.length}`}>{b.text}</h3> : <p key={`p-${out.length}`}><InlineText text={b.text} /></p>);
    }
  }
  flush();
  return (
    <div className="limitations-doc" data-doc={doc.path}>
      <p className="muted small">From <code>{doc.path}</code> (SHA-256 <code>{doc.sha256.slice(0, 12)}…</code>).</p>
      {out}
    </div>
  );
}

function RecordLimitations({ detail }: { detail: Detail }) {
  return (
    <>
      <h3>This record&apos;s assumed rules, treatments and control-day exclusions</h3>
      <ul className="record-limitations">
        {detail.limitations.map((l, i) => (
          <li key={i} data-kind={l.kind}><span className="tag">{l.kind.replace(/_/g, " ")}</span> {l.text}</li>
        ))}
      </ul>
    </>
  );
}

// --- the page ---------------------------------------------------------------------------------------------------------------

/** `verify` re-runs through the API; leave it out in snapshot mode, where `data.stored` holds the stored answers. */
function WhatIfSection({ list, incident }: { list: ValidationList; incident: Incident | null }) {
  const whatIf = whatIfOf(list.records, incident);
  return whatIf ? <WhatIfPanel whatIf={whatIf} /> : <p className="muted">No baseline validation record.</p>;
}

export function ValidationView({ data, params, verify }: { data: ValidationPageData; params: ValidationParams; verify?: Verify }) {
  const list = data.list.kind === "ok" ? data.list.data : null;
  const baseline = data.baseline?.kind === "ok" ? data.baseline.data : null;
  const selected = data.selected?.kind === "ok" ? data.selected.data : baseline;
  const airports = baseline?.positions.included.reporting_airports.airports ?? [params.airport];
  const unknownVariant = list && !list.records.some((r) => r.variant === params.variant);
  return (
    <div className="validation">
      <h1>Simulation &amp; Validation</h1>
      <nav className="panel view-links" aria-label="Sections">
        <ul className="inline-links">
          {[["series", "Hourly series"], ["totals", "Totals"], ["what-if", "What if?"], ["states", "Airport states"], ["control-days", "Control days"], ["mechanism", "Mechanism panels"], ["runs", "Run records"], ["limitations", "Limitations"]].map(([id, text]) => (
            <li key={id}><a href={`#${id}`}>{text}</a></li>
          ))}
        </ul>
      </nav>
      {unknownVariant ? <p className="notice notice-missing">No variant named {params.variant}; showing the baseline.</p> : null}
      <Result result={data.list} ok={() => null} />

      <Section id="series" title={`Hourly D and M, network, ${groupOf(params.metric) === RAW ? "total excess departure delay minutes" : "excess departure delay minutes per scheduled departure"}`}>
        {data.baseline ? <Result result={data.baseline} ok={(b) => (list && selected ? <Hero params={params} baseline={b} selected={selected} list={list} /> : null)} /> : null}
      </Section>

      <Section id="totals" title="Totals over the summary window">
        {selected ? <Totals detail={selected} params={params} /> : data.selected ? <Result result={data.selected} ok={() => null} /> : null}
      </Section>

      <Section id="what-if" title="What if?">
        {list ? <WhatIfSection list={list} incident={data.incident.kind === "ok" ? data.incident.data : null} /> : null}
      </Section>
      <Section id="states" title={`Airport states over time: ${params.airport}`}>
        <StatesSection data={data} params={params} airports={airports} />
      </Section>

      <Section id="control-days" title="Control-day decisions">
        {baseline ? <Result result={data.sources} ok={(sources) => <ControlDays detail={baseline} sources={sources} />} /> : null}
      </Section>

      <Section id="mechanism" title="Approximate mechanism comparison — not causal proof">
        {data.panels ? <Result result={data.panels} ok={(p) => <Mechanism panels={p} />} /> : null}
      </Section>

      <Section id="runs" title="Run records">
        <Result result={data.scenarios} ok={() => <RunRecords runs={data.runs} verify={verify} stored={data.stored} />} />
      </Section>

      <Section id="limitations" title="Limitations">
        <Result result={data.limitations} ok={(doc) => <LimitationsDocView doc={doc} />} />
        {baseline ? <RecordLimitations detail={baseline} /> : null}
      </Section>
    </div>
  );
}
