/**
 * The aircraft's day: the tail's rotation chain on one horizontal UTC axis, four lanes (scheduled, observed, simulated
 * without a ground stop, simulated with it), the traced flight outlined, the selected ground-stop window shaded in every
 * lane. A server component: positions are percentages of the axis, so the drawing scales to its container; the timeline
 * has a minimum width inside a horizontally scrolling wrapper (`.canvas-wrap`), so the page itself never overflows.
 * Every value is in the table under the figure (a text alternative) with its label.
 */
import { CellValue, ColumnHeader, LabelChip, Labelled } from "@/components/Labelled";
import { OptionalTime, Time } from "@/components/trace/Time";
import { formatShortUtc, formatUtcTime } from "@/lib/format";
import { axisOf, pct, type Axis, type Leg, type Span, type Window } from "@/lib/trace";

type LaneKey = "scheduled" | "observed" | "sim_no_outage" | "sim_outage";

const LANES: { key: LaneKey; name: string; pick: (l: Leg) => Span | null }[] = [
  { key: "scheduled", name: "Scheduled", pick: (l) => l.scheduled },
  { key: "observed", name: "Observed (BTS)", pick: (l) => l.observed },
  { key: "sim_no_outage", name: "Simulated, no ground stop", pick: (l) => l.simulated.no_outage },
  { key: "sim_outage", name: "Simulated, ground stop", pick: (l) => l.simulated.outage },
];

/** Every `step`-th hour tick, so the labels never touch at the timeline's minimum width. */
function tickStep(axis: Axis): number {
  return Math.max(1, Math.ceil(axis.ticks.length / 10));
}

function figureLabel(legs: Leg[], axis: Axis, w: Window | null): string {
  const mine = legs.find((l) => l.isThis);
  return (
    `The tail's day on one UTC axis from ${formatShortUtc(axis.ticks[0] ?? "")} to ${formatShortUtc(axis.ticks.at(-1) ?? "")}, in four lanes: scheduled, observed, ` +
    "simulated without a ground stop and simulated with it. " +
    `Each bar is one leg of the rotation${mine ? `; the traced flight, ${mine.route}, is outlined` : ""}. ` +
    (legs.some((l) => l.isNext) ? "The next leg is outlined with a dashed line, and its observed departure delay is flagged under the lanes. " : "") +
    (w ? `The selected ground-stop window, ${formatUtcTime(w.start)} to ${formatUtcTime(w.end)}, is shaded in every lane. ` : "") +
    "Every value is in the table below the figure."
  );
}

export function RotationTimeline({ legs, window: w }: { legs: Leg[]; window: Window | null }) {
  const axis = axisOf(legs, w);
  const step = tickStep(axis);
  const band = w ? { left: pct(axis, w.start), width: pct(axis, w.end) - pct(axis, w.start) } : null;
  const next = legs.find((l) => l.isNext) ?? null;
  const flagAt = next?.observed ? pct(axis, next.observed.start) : null;
  return (
    <figure className="trace-figure">
      <div className="canvas-wrap">
        <div className="trace-timeline" role="img" aria-label={figureLabel(legs, axis, w)} data-legs={legs.length}>
          <div className="trace-row trace-axis" aria-hidden="true">
            <span className="trace-lane-name" />
            <span className="trace-track">
              {axis.ticks.map((t, i) =>
                i % step === 0 ? (
                  <span key={t} className="trace-tick" style={{ left: `${pct(axis, t)}%` }}>
                    <time dateTime={t}>{i === 0 || t.endsWith("T00:00:00Z") ? formatShortUtc(t) : formatUtcTime(t)}</time>
                  </span>
                ) : null,
              )}
            </span>
          </div>
          {LANES.map((lane) => (
            <div className="trace-row" key={lane.key} data-lane={lane.key}>
              <span className="trace-lane-name">{lane.name}</span>
              <span className="trace-track">
                {band ? <span className="trace-band" data-band="ground-stop" style={{ left: `${band.left}%`, width: `${band.width}%` }} /> : null}
                {legs.map((l) => {
                  const span = lane.pick(l);
                  if (!span) return null;
                  const left = pct(axis, span.start);
                  return (
                    <span
                      key={l.flight.flight_id}
                      className={`trace-leg trace-leg-${lane.key}${l.isThis ? " trace-leg-this" : ""}${l.isNext && lane.key === "observed" ? " trace-leg-next" : ""}`}
                      style={{ left: `${left}%`, width: `${Math.max(0.4, pct(axis, span.end) - left)}%` }}
                      data-flight={l.flight.flight_id}
                      data-this={l.isThis ? "true" : undefined}
                      data-next={l.isNext ? "true" : undefined}
                      title={`${l.flight.airline}${l.flight.flight_number} ${l.route}, ${lane.name.toLowerCase()}: ${formatUtcTime(span.start)} to ${formatUtcTime(span.end)}`}
                    >
                      {l.route}
                    </span>
                  );
                })}
              </span>
            </div>
          ))}
          {next && flagAt !== null ? (
            <div className="trace-row" data-lane="carry">
              <span className="trace-lane-name">Next leg, observed delay</span>
              <span className="trace-track trace-track-flag">
                <span className={flagAt > 60 ? "trace-flag trace-flag-end" : "trace-flag"} style={{ left: `${flagAt}%` }} data-flight={next.flight.flight_id} data-flag="next-leg-delay">
                  <span className="trace-flag-route">{next.route}</span> <Labelled v={next.observedDelay} exact />
                </span>
              </span>
            </div>
          ) : null}
        </div>
      </div>
      <figcaption className="small muted">
        <span className="trace-key trace-key-this" aria-hidden="true" /> The traced flight is outlined.{" "}
        {next ? (
          <>
            <span className="trace-key trace-key-next" aria-hidden="true" /> The next leg is outlined with a dashed line, and its observed delay is flagged under the lanes.{" "}
          </>
        ) : null}
        <span className="trace-key trace-key-band" aria-hidden="true" /> Shaded: the selected ground-stop window
        {w ? (
          <>
            , <Time iso={w.start} /> to <Time iso={w.end} />
          </>
        ) : null}
        , an assumed reading of the sources. Observed times are BTS; simulated times are modelled.
      </figcaption>
      <details className="text-alternative">
        <summary>The rotation as a table</summary>
        <div className="table-scroll">
          <table className="trace-rotation">
            <caption>One row per leg of the tail&apos;s day, in scheduled order. Times are UTC.</caption>
            <thead>
              <tr>
                <th scope="col">Flight</th>
                <th scope="col">Scheduled departure</th>
                <th scope="col">Observed departure</th>
                <th scope="col"><ColumnHeader label="observed" unit="minutes">Observed delay</ColumnHeader></th>
                <th scope="col">Simulated departure, no ground stop</th>
                <th scope="col"><ColumnHeader label="modelled" unit="minutes">Simulated delay, no ground stop</ColumnHeader></th>
                <th scope="col">Simulated departure, ground stop</th>
                <th scope="col"><ColumnHeader label="modelled" unit="minutes">Simulated delay, ground stop</ColumnHeader></th>
              </tr>
            </thead>
            <tbody>
              {legs.map((l) => (
                <tr key={l.flight.flight_id} data-flight={l.flight.flight_id} data-this={l.isThis ? "true" : undefined} data-next={l.isNext ? "true" : undefined} className={l.isThis ? "trace-row-this" : l.isNext ? "trace-row-next" : undefined}>
                  <th scope="row">
                    <span className="ident">{l.flight.airline}{l.flight.flight_number}</span> {l.route}
                    {l.isThis ? <> <span className="tag">traced</span></> : null}
                    {l.isNext ? <> <span className="tag">next leg</span></> : null}
                  </th>
                  <td><Time iso={l.scheduled.start} /></td>
                  <td><OptionalTime iso={l.observed?.start} /></td>
                  <td><CellValue v={l.observedDelay} column="observed" exact /></td>
                  <td><OptionalTime iso={l.simulated.no_outage?.start} missing="not simulated" /></td>
                  <td>{l.simulatedDelay.no_outage ? <CellValue v={l.simulatedDelay.no_outage} column="modelled" exact /> : <span className="muted">not simulated</span>}</td>
                  <td><OptionalTime iso={l.simulated.outage?.start} missing="not simulated" /></td>
                  <td>{l.simulatedDelay.outage ? <CellValue v={l.simulatedDelay.outage} column="modelled" exact /> : <span className="muted">not simulated</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="muted small">
          A leg with no simulated entry is outside the runs: it departed before the model starts, or it was removed from them (cancelled or diverted).{" "}
          <LabelChip label="observed" /> values are BTS; <LabelChip label="modelled" /> values are the simulation&apos;s.
        </p>
      </details>
    </figure>
  );
}
