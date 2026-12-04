/**
 * Trace a flight (/trace): one flight's day in five linked steps, top to bottom. Each step is a short card from a different
 * source: the official statements (claims), the BTS schedule, the aircraft's rotation, the simulation, and BTS actuals.
 * Every number is a labelled value with its chip; every time is a <time> element. The wording says "reproduced",
 * "attributed", "modelled" and "observed", never a causal word (evidence-integrity steering). All values come from the
 * API or snapshot responses (lib/trace.ts); a single flight is a worked example, not a validation of the model.
 */
import Link from "next/link";
import type { ReactNode } from "react";

import { CellValue, ColumnHeader, Labelled, LabelledText } from "@/components/Labelled";
import { Result } from "@/components/Notice";
import { RotationTimeline } from "@/components/trace/RotationTimeline";
import { OptionalTime, Time } from "@/components/trace/Time";
import { TracePicker } from "@/components/trace/TracePicker";
import type { Component } from "@/lib/flights";
import { durationText } from "@/lib/hero";
import { hrefWith, DEFAULTS, type Flight } from "@/lib/network";
import {
  barScale,
  CAUSES,
  causeLine,
  causesOf,
  DEFAULT_RULE_TEXT,
  evidenceOf,
  legsOf,
  residualOf,
  runOf,
  windowOf,
  type EvidenceModel,
  type EvidenceReading,
  type RunComponents,
  type TraceData,
  type Window,
} from "@/lib/trace";
import type { Claim, Incident } from "@/lib/types";

const COMPONENT_TEXT: Record<Component, { name: string; text: string }> = {
  pre_t0_backlog: { name: "Pre-T0 backlog", text: "Delay already accrued before the model starts (T0). A diagnostic: it is the same in both runs." },
  rotation_wait: { name: "Rotation wait", text: "Wait for the aircraft's previous leg to arrive and turn around." },
  outage_hold: { name: "Outage hold", text: "Time held while the ground-stop window was in force." },
  capacity_queue: { name: "Departure-rate queue", text: "Wait in the airport's departure queue, at the calibrated throughput proxy." },
};

const RUN_NAME = { no_outage: "No ground stop run", outage: "Ground stop run" } as const;

const STEPS = [
  { id: "step-evidence", title: "The evidence" },
  { id: "step-schedule", title: "The schedule" },
  { id: "step-day", title: "The aircraft's day" },
  { id: "step-model", title: "What the model says" },
  { id: "step-actual", title: "What actually happened" },
] as const;

function Step({ index, children }: { index: number; children: ReactNode }) {
  const step = STEPS[index]!;
  const next = STEPS[index + 1];
  return (
    <li className="panel trace-step" id={step.id} aria-labelledby={`${step.id}-title`} data-step={step.id}>
      <h2 id={`${step.id}-title`}>{step.title}</h2>
      {children}
      {next ? (
        <p className="trace-next small">
          <Link href={`#${next.id}`}>Next: {next.title.toLowerCase()}</Link>
        </p>
      ) : null}
    </li>
  );
}

// --- 1. the evidence ----------------------------------------------------------------------------------------------

function ReadingItem({ reading, boundary }: { reading: EvidenceReading; boundary: "start" | "end" }) {
  return (
    <li className={reading.selected ? "trace-reading trace-reading-selected" : "trace-reading"} data-reading={boundary} data-candidate={reading.candidate}>
      <p>
        <strong className="ident">{reading.candidate}</strong>: model reading <Time iso={reading.reading} />
        {reading.selected ? <> (the reading the model uses, <span className="tag">assumed</span>)</> : null}
      </p>
      <p className="muted small">{reading.note}</p>
      {reading.claims.length === 0 ? <p className="muted small">No claim states this reading.</p> : null}
      {reading.claims.map((c) => {
        const src = (c.sources ?? []).find((s) => s.source_id === reading.sourceId);
        return (
          <blockquote className="quote" key={c.id} data-claim={c.id}>
            <p>
              <Link href={`/evidence#claim-${c.id}`} className="claim-link">{c.id}</Link> <span className="tag" data-field="classification">{c.classification}</span>{" "}
              {src?.excerpt ? <>&ldquo;{src.excerpt}&rdquo;</> : c.text}
            </p>
            {src ? <p className="muted small">{src.publisher}, {src.title}, {src.locator}</p> : null}
          </blockquote>
        );
      })}
      {reading.supporting.length ? (
        <div data-field="supporting">
          <p className="muted small">Supporting claims, other sources</p>
          {reading.supporting.map((c) => {
            const src = (c.sources ?? [])[0];
            return (
              <blockquote className="quote" key={c.id} data-claim={c.id} data-supporting="true">
                <p>
                  <Link href={`/evidence#claim-${c.id}`} className="claim-link">{c.id}</Link> <span className="tag" data-field="classification">{c.classification}</span>{" "}
                  {src?.excerpt ? <>&ldquo;{src.excerpt}&rdquo;</> : c.text}
                </p>
                {src ? <p className="muted small">{src.publisher}, {src.title}, {src.locator}</p> : null}
                {c.uncertainty_note ? <p className="muted small">{c.uncertainty_note}</p> : null}
              </blockquote>
            );
          })}
        </div>
      ) : null}
    </li>
  );
}

function EvidenceBody({ model }: { model: EvidenceModel }) {
  const w = model.window;
  return (
    <>
      <p>
        The ground-stop window the model uses runs from <Time iso={w.start} /> to <Time iso={w.end} />,{" "}
        <LabelledText label="modelled">{durationText(w.minutes)}</LabelledText>. The window is an <span className="tag">{w.classification}</span> reading of the sources: {w.rationale}
      </p>
      {(["start", "end"] as const).map((boundary) => (
        <div key={boundary} data-boundary={boundary}>
          <h3>{boundary === "start" ? "When the stop was ordered" : "When the stop was lifted"}</h3>
          <ul className="trace-readings">
            {model.readings[boundary].map((r) => (
              <ReadingItem key={r.candidate} reading={r} boundary={boundary} />
            ))}
          </ul>
        </div>
      ))}
      {model.conflicts.map((c) => {
        const times = [...new Set(c.readings.map((r) => r.boundary.model_reading_utc))].sort();
        const ids = [...new Set(c.readings.flatMap((r) => r.claims.map((x) => x.id)))].sort();
        return (
          <p className="notice notice-missing" role="note" data-conflict={c.boundary} key={c.boundary}>
            The sources disagree on the {c.boundary}:{" "}
            {times.map((t, i) => (
              <span key={t}>{i ? " vs " : ""}<Time iso={t} /></span>
            ))}{" "}
            (
            {ids.map((id, i) => (
              <span key={id}>{i ? ", " : ""}<Link href={`/evidence#claim-${id}`}>{id}</Link></span>
            ))}
            ). The model uses <Time iso={w[c.boundary]} />.{" "}
            <Link href="/evidence#conflicts-title">See the conflict on the Evidence page</Link>.
          </p>
        );
      })}
      <p className="small">
        <Link href="/evidence">See every claim and source</Link>
      </p>
    </>
  );
}

// --- 2. the schedule ----------------------------------------------------------------------------------------------

function ScheduleBody({ flight, dataset }: { flight: Flight; dataset: string | null }) {
  return (
    <>
      <dl className="facts" data-testid="schedule">
        <div>
          <dt>Flight</dt>
          <dd><span className="ident">{flight.airline}{flight.flight_number}</span></dd>
        </div>
        <div>
          <dt>Route</dt>
          <dd>{flight.origin} &rarr; {flight.dest}</dd>
        </div>
        <div>
          <dt>Scheduled departure</dt>
          <dd><Time iso={flight.sched_dep_utc} /></dd>
        </div>
        <div>
          <dt>Scheduled arrival</dt>
          <dd><Time iso={flight.sched_arr_utc} /></dd>
        </div>
        <div>
          <dt>Tail number</dt>
          <dd>
            {flight.tail ? (
              <Link href={`${hrefWith(DEFAULTS, { airport: flight.origin, tail: flight.tail })}#details`} className="ident">{flight.tail}</Link>
            ) : (
              <span className="muted">none in the BTS record</span>
            )}
          </dd>
        </div>
      </dl>
      <p className="muted small">
        Source: <cite>{dataset ?? "the BTS on-time record"}</cite>. Flight id <code className="ident">{flight.flight_id}</code>. Times are UTC; hover for US Eastern.
      </p>
    </>
  );
}

// --- 4. what the model says ---------------------------------------------------------------------------------------

function StackedBars({ runs }: { runs: RunComponents[] }) {
  const scale = barScale(runs);
  return (
    <div className="trace-bars" data-testid="stacked-bars">
      {runs.map((run) => (
        <div className="trace-bar-row" key={run.run} data-run={run.run}>
          <span className="trace-bar-name">{RUN_NAME[run.run]}</span>
          <div
            className="trace-bar"
            role="img"
            aria-label={`${RUN_NAME[run.run]}: the four delay components, attributed (model), as one bar. The values are in the table below.`}
          >
            {run.fixed
              ? null
              : run.parts.map((p) => (
                  <span
                    key={p.key}
                    className={`trace-seg trace-seg-${p.key}`}
                    style={{ width: `${((p.value.value ?? 0) / scale) * 100}%` }}
                    data-component={p.key}
                    data-value={p.value.value ?? ""}
                  />
                ))}
          </div>
          <span className="trace-bar-total"><Labelled v={run.total} exact /></span>
        </div>
      ))}
      <ul className="trace-legend small">
        {(Object.keys(COMPONENT_TEXT) as Component[]).map((key) => (
          <li key={key}>
            <span className={`trace-swatch trace-seg-${key}`} aria-hidden="true" /> <strong>{COMPONENT_TEXT[key].name}</strong> <code>{key}</code>: {COMPONENT_TEXT[key].text}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ComponentsTable({ runs }: { runs: RunComponents[] }) {
  return (
    <div className="table-scroll">
      <table className="trace-components">
        <caption>The four delay components of this flight, in minutes, in each run. They are consecutive intervals that add up to the simulated delay.</caption>
        <thead>
          <tr>
            <th scope="col">Component</th>
            {runs.map((r) => (
              <th scope="col" key={r.run}><ColumnHeader label="attributed_model" unit="minutes">{RUN_NAME[r.run]}</ColumnHeader></th>
            ))}
          </tr>
        </thead>
        <tbody>
          {(Object.keys(COMPONENT_TEXT) as Component[]).map((key) => (
            <tr key={key} data-component={key}>
              <th scope="row">{COMPONENT_TEXT[key].name} <code>{key}</code></th>
              {runs.map((r) => (
                <td key={r.run}>{r.fixed ? <span className="muted">fixed at observed</span> : <CellValue v={r.parts.find((p) => p.key === key)!.value} column="attributed_model" exact />}</td>
              ))}
            </tr>
          ))}
          <tr data-row="sum">
            <th scope="row">Sum of the four components</th>
            {runs.map((r) => (
              <td key={r.run} data-sum={r.sumMatches ? "matches" : "differs"}>
                {r.fixed ? <span className="muted">fixed at observed</span> : <CellValue v={r.sum} column="attributed_model" exact />}
              </td>
            ))}
          </tr>
          <tr data-row="total">
            <th scope="row">Simulated departure delay</th>
            {runs.map((r) => (
              <td key={r.run}><CellValue v={r.total} column="attributed_model" exact /></td>
            ))}
          </tr>
          <tr data-row="start">
            <th scope="row">Simulated departure (UTC)</th>
            {runs.map((r) => (
              <td key={r.run}><Time iso={r.start} /></td>
            ))}
          </tr>
        </tbody>
      </table>
    </div>
  );
}

function ModelBody({ flight }: { flight: Flight }) {
  const runs = [runOf("no_outage", flight.simulated?.no_outage ?? null), runOf("outage", flight.simulated?.outage ?? null)].filter((r): r is RunComponents => r !== null);
  if (runs.length === 0) {
    return <p className="notice notice-missing" role="status">This flight is not in the runs (fate: {flight.fate}), so the model has nothing to say about it.</p>;
  }
  const outage = runs.find((r) => r.run === "outage");
  return (
    <>
      <p>
        The delay of one simulated flight is split into four consecutive intervals, each a modelled share, attributed (model). They add up to the simulated delay.
        {outage ? (
          <>
            {" "}In the ground-stop run, <Labelled v={outage.parts.find((p) => p.key === "outage_hold")!.value} exact /> of this flight&apos;s wait is the outage hold.
          </>
        ) : null}
      </p>
      <StackedBars runs={runs} />
      <ComponentsTable runs={runs} />
      {runs.some((r) => r.fixed) ? (
        <p className="muted small" role="note">When a run fixes a flight&apos;s start at its observed departure (its position is not simulated), the run has no components for it.</p>
      ) : null}
      {runs.some((r) => !r.fixed && !r.sumMatches) ? (
        <p className="notice notice-error" role="note">The components do not add up to the simulated delay for this flight. This is a data problem, not a result.</p>
      ) : null}
    </>
  );
}

// --- 5. what actually happened ------------------------------------------------------------------------------------

/** BTS delay-cause minutes of the traced flight and of the next leg, with the labels the Mechanism panel uses. */
function CausesTable({ flight, next, window: w }: { flight: Flight; next: Flight | null; window: Window | null }) {
  const columns = [
    { f: flight, role: "this flight", causes: causesOf(flight) },
    ...(next ? [{ f: next, role: "next leg", causes: causesOf(next) }] : []),
  ];
  return (
    <div data-testid="causes">
      <h3>BTS delay-cause minutes</h3>
      <div className="table-scroll">
        <table className="trace-causes">
          <caption>
            What the airline reported to BTS for this flight{next ? " and for the next leg of its rotation" : ""}, in minutes. These are arrival-side minutes: BTS fills them only for flights that arrive fifteen or more minutes late.
          </caption>
          <thead>
            <tr>
              <th scope="col">Cause</th>
              {columns.map((c) => (
                <th scope="col" key={c.f.flight_id} data-flight={c.f.flight_id}>
                  <span className="ident">{c.f.airline}{c.f.flight_number}</span> {c.f.origin}&rarr;{c.f.dest} <span className="muted">({c.role})</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {CAUSES.map((cause) => (
              <tr key={cause.key} data-cause={cause.key}>
                <th scope="row">{cause.name}</th>
                {columns.map((c) => {
                  const v = c.causes?.find((x) => x.key === cause.key)?.value ?? null;
                  return (
                    <td key={c.f.flight_id}>
                      {v && v.value !== null ? <Labelled v={v} /> : <span className="muted">{c.causes ? "not reported by BTS" : "not in this response"}</span>}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!next ? <p className="muted small">This is the last leg of the rotation in the data, so there is no next leg to carry a delay into.</p> : null}
      <p className="small" data-testid="cause-line">{causeLine(flight, w)}</p>
      <p className="muted small">
        The same five causes, summed by airport and hour, are in the <Link href="/validation#mechanism">Mechanism panel</Link>.
      </p>
    </div>
  );
}

function ActualBody({ flight, next, window: w }: { flight: Flight; next: Flight | null; window: Window | null }) {
  const out = flight.simulated?.outage ?? null;
  const diff = residualOf(flight.observed_departure_delay, out?.departure_delay ?? null);
  return (
    <>
      <div className="table-scroll">
        <table className="trace-actuals">
          <caption>This flight&apos;s departure as BTS recorded it, next to the model&apos;s ground-stop run. Times are UTC.</caption>
          <thead>
            <tr>
              <th scope="col"><span className="sr-only">Quantity</span></th>
              <th scope="col">Observed (BTS)</th>
              <th scope="col">Model, ground stop run</th>
              <th scope="col">Difference</th>
            </tr>
          </thead>
          <tbody>
            <tr data-row="departure">
              <th scope="row">Departure</th>
              <td><OptionalTime iso={flight.actual_dep_utc} missing="no departure recorded" /></td>
              <td><OptionalTime iso={out?.sim_start_utc} missing="not simulated" /></td>
              <td><span className="muted">in the delay row</span></td>
            </tr>
            <tr data-row="delay">
              <th scope="row">Departure delay</th>
              <td><Labelled v={flight.observed_departure_delay} exact /></td>
              <td>{out ? <Labelled v={out.departure_delay} exact /> : <span className="muted">not simulated</span>}</td>
              <td><Labelled v={diff} exact /></td>
            </tr>
          </tbody>
        </table>
      </div>
      <p className="muted small">
        The difference is observed minus modelled delay, the same sign as R in the validation: above zero, the model departs this flight earlier than BTS records.
        The observed delay is this flight&apos;s whole departure delay, not the excess over the control days that D measures, so this is a single-flight comparison, not the validation R.
        The model is checked on airport and network totals, not flight by flight.
      </p>
      {out?.fixed_at_observed ? <p className="muted small" role="note">The model fixes this flight at its observed departure, so the difference is zero by construction.</p> : null}
      <CausesTable flight={flight} next={next} window={w} />
    </>
  );
}

// --- the page -----------------------------------------------------------------------------------------------------

export const CLOSING_LINE =
  "Every step above comes from a different source: official statements, the BTS schedule, aircraft rotations, the simulation, and BTS actuals. EVENTWEFT stitches them into one story.";

export function TraceView({ data }: { data: TraceData }) {
  const airport = data.airport.kind === "ok" ? data.airport.data : null;
  const flight = airport && data.flightId ? (airport.departures.find((f) => f.flight_id === data.flightId) ?? null) : null;
  const incident: Incident | null = data.incident.kind === "ok" ? data.incident.data : null;
  const claims: Claim[] | null = data.claims.kind === "ok" ? data.claims.data : null;
  const evidence = incident && claims ? evidenceOf(incident, claims) : null;
  const w = incident ? windowOf(incident) : null;
  const dataset = airport?.dataset_evidence.find((e) => e.kind === "dataset")?.description ?? null;
  const tail = data.tail?.kind === "ok" ? data.tail.data : null;
  const legs = tail && flight ? legsOf(tail, flight.flight_id) : [];

  return (
    <div className="trace" data-testid="trace">
      <section className="panel trace-intro" aria-labelledby="trace-title">
        <h1 id="trace-title">Trace a flight</h1>
        <p className="hero-sub">
          One aircraft&apos;s day, end to end, in five steps. Each step comes from a different source, from the statements that set the ground-stop window to what BTS recorded for this flight.
        </p>
        {data.how === "default" ? (
          <div data-how="default">
            <p>No flight was named in the link, so this is the default flight. It is chosen from the data by a fixed rule, not by hand.</p>
            <details className="text-alternative">
              <summary>How the default flight was chosen</summary>
              <ol className="trace-rule">
                {DEFAULT_RULE_TEXT.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ol>
            </details>
          </div>
        ) : null}
        {data.how === "picked" ? <p data-how="picked">This is the flight named in the link.</p> : null}
        {data.how === "unknown" ? (
          <p className="notice notice-missing" role="status" data-how="unknown">
            No departure <span className="ident">{data.params.flight}</span> from {data.params.airport} in this data. Pick one below.
          </p>
        ) : null}
        {data.how === "none" && airport ? (
          <p className="notice notice-missing" role="status" data-how="none">
            {data.params.airport === "ATL" ? "No ATL departure met the default rule." : "Choose a departure from this airport to trace it."}
          </p>
        ) : null}
        <Result result={data.airport} ok={() => null} />
        <TracePicker
          network={data.network.kind === "ok" ? data.network.data : null}
          airport={data.params.airport}
          detail={airport}
          flightId={flight?.flight_id ?? null}
          tail={flight?.tail ?? null}
          showingDefault={data.how === "default"}
        />
        {flight ? (
          <nav aria-label="Steps" className="trace-index">
            <ul>
              {STEPS.map((s) => (
                <li key={s.id}><Link href={`#${s.id}`}>{s.title}</Link></li>
              ))}
            </ul>
          </nav>
        ) : null}
      </section>

      {flight ? (
        <>
          <ol className="trace-steps">
            <Step index={0}>
              {incident === null ? <Result result={data.incident} ok={() => null} /> : claims === null ? <Result result={data.claims} ok={() => null} /> : evidence ? <EvidenceBody model={evidence} /> : <p className="muted">The incident has no selected ground-stop window.</p>}
            </Step>
            <Step index={1}>
              <ScheduleBody flight={flight} dataset={dataset} />
            </Step>
            <Step index={2}>
              {!flight.tail ? (
                <p className="notice notice-missing" role="status">This flight has no tail number in the BTS record, so there is no rotation to show.</p>
              ) : data.tail && data.tail.kind !== "ok" ? (
                <Result result={data.tail} ok={() => null} />
              ) : (
                <>
                  <p>
                    Aircraft <span className="ident">{flight.tail}</span> flew <LabelledText label="observed">{legs.length} legs</LabelledText> that day. Scheduled, observed and simulated times for each leg share one axis. Each leg waits for the one before it, so a delay early in the day is carried along the rotation in the model.
                  </p>
                  <RotationTimeline legs={legs} window={w} />
                </>
              )}
            </Step>
            <Step index={3}>
              <ModelBody flight={flight} />
            </Step>
            <Step index={4}>
              <ActualBody flight={flight} next={legs.find((l) => l.isNext)?.flight ?? null} window={w} />
            </Step>
          </ol>
          <p className="panel trace-closing" data-testid="closing">{CLOSING_LINE}</p>
        </>
      ) : null}
    </div>
  );
}
