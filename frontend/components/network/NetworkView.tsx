/**
 * Dependency Network (requirements 11.3 and 11.4, design 10.3): the airport graph, the drill-down from an airport to its
 * flights and to one aircraft's rotation chain, the edge inspector, position-unknown flags, and a text alternative.
 */
import Link from "next/link";

import { CellValue, ColumnHeader, LabelChip, Labelled } from "@/components/Labelled";
import { AirportTable, EdgeTable } from "@/components/network/DataTables";
import { FlightsTable } from "@/components/network/FlightsTable";
import { NetworkCanvas } from "@/components/network/NetworkCanvas";
import { ArtifactsMissing, Result } from "@/components/Notice";
import { chainText, COMPONENTS, toRows } from "@/lib/flights";
import { formatUtc, formatUtcTime, formatValue } from "@/lib/format";
import { columnLabelOf } from "@/lib/labels";
import {
  buildModel,
  DEFAULT_THRESHOLD,
  hrefWith,
  scaleFor,
  UNDEFINED_FILL,
  type AirportDetail,
  type Colour,
  type Dependency,
  type Evidence,
  type Network,
  type NetworkPageData,
  type NetworkParams,
  type TailDetail,
  type ViewModel,
} from "@/lib/network";
import type { LabelledValue } from "@/lib/types";

const COLOUR_TEXT: Record<Colour, { button: string; name: string; label: string }> = {
  D: { button: "Colour by D", name: "D: observed excess", label: "attributed_data" },
  M: { button: "Colour by M", name: "M: modelled excess", label: "attributed_model" },
  R: { button: "Colour by R (not reproduced)", name: "R: observed excess not reproduced", label: "residual" },
};

function Controls({ params, model }: { params: NetworkParams; model: ViewModel }) {
  return (
    <div className="network-controls">
      <div className="toggle" role="group" aria-label="Airports shown">
        <Link className="toggle-button" aria-current={params.view === "reporting" ? "true" : undefined} href={hrefWith(params, { view: "reporting" })}>
          Reporting airports
        </Link>
        <Link className="toggle-button" aria-current={params.view === "all" ? "true" : undefined} href={hrefWith(params, { view: "all" })}>
          All airports
        </Link>
      </div>
      <div className="toggle" role="group" aria-label="Node colour">
        {(["D", "M", "R"] as const).map((c) => (
          <Link key={c} className="toggle-button" aria-current={params.colour === c ? "true" : undefined} href={hrefWith(params, { colour: c })}>
            {COLOUR_TEXT[c].button}
          </Link>
        ))}
      </div>
      <form className="threshold" action="/network" method="get">
        {params.view !== "reporting" ? <input type="hidden" name="view" value={params.view} /> : null}
        {params.colour !== "D" ? <input type="hidden" name="colour" value={params.colour} /> : null}
        <label>
          Show edges with at least{" "}
          <input type="number" name="threshold" min={1} max={1000} defaultValue={params.threshold} aria-describedby="threshold-note" /> rotation links
        </label>{" "}
        <button type="submit">Apply</button>
        <span id="threshold-note" className="muted small block">
          {model.edges.length} of {model.shownBeforeThreshold} edges shown; default {DEFAULT_THRESHOLD[params.view]} in this view.
        </span>
      </form>
    </div>
  );
}

/** One header line with the unit and label chip, then a compact colour bar with the bin edges under it. */
function Legend({ params }: { params: NetworkParams }) {
  const text = COLOUR_TEXT[params.colour];
  const scale = scaleFor(params.colour);
  const n = scale.bins.length;
  const edges = scale.bins.slice(1).map((b) => b.lo!);
  return (
    <section className="network-legend" aria-labelledby="legend-title" data-scale={scale.kind}>
      <h3 id="legend-title" className="legend-header">
        <span>{text.name} per scheduled departure, summary window</span> <span className="labelled-unit">(min / scheduled departure)</span>{" "}
        <LabelChip label={text.label} />
      </h3>
      <div className="colour-bar" role="img" aria-label={`Colour scale with bin edges at ${edges.map((e) => formatValue(e, "minutes")).join(", ")} minutes per scheduled departure.`}>
        {scale.bins.map((b, i) => (
          <span key={i} className="colour-bar-step" data-bin={i} style={{ backgroundColor: b.colour }} />
        ))}
      </div>
      <div className="colour-bar-ticks" aria-hidden="true">
        {edges.map((e, i) => (
          <span key={i} className="colour-bar-tick" style={{ left: `${((i + 1) / n) * 100}%` }}>
            {formatValue(e, "minutes")}
          </span>
        ))}
      </div>
      <p className="legend-undefined small">
        <span className="swatch swatch-undefined" style={{ backgroundColor: UNDEFINED_FILL }} aria-hidden="true" /> undefined: no scheduled departure in the
        window, or no validation record
      </p>
      <p className="muted small">
        {scale.kind === "sequential"
          ? "D and M share this scale, dark to bright, so the two colourings compare directly."
          : "Diverging, centred on 0. Pink: the model reproduces less excess than observed. Blue-violet: the model gives more."}{" "}
        Hover or focus an airport for its exact value.
      </p>
    </section>
  );
}

function EvidenceList({ evidence }: { evidence: Evidence[] }) {
  if (evidence.length === 0) return <p className="muted small">No evidence listed.</p>;
  return (
    <ul className="evidence-list">
      {evidence.map((e, i) => (
        <li key={i}>
          {e.kind === "dataset" ? (
            <>
              {e.description} <span className="muted small">SHA-256 <code>{e.sha256?.slice(0, 16)}…</code></span>
            </>
          ) : e.kind === "calibration" ? (
            <>
              Calibration days {e.days?.join(", ")}. <span className="muted small">{e.note}</span>
            </>
          ) : e.kind === "claim" ? (
            <Link href={`/evidence#claim-${e.claim_id}`}>Claim {e.claim_id}</Link>
          ) : (
            <span>{JSON.stringify(e)}</span>
          )}
        </li>
      ))}
    </ul>
  );
}

function EdgeInspector({ network, id, params }: { network: Network; id: string; params: NetworkParams }) {
  const edge = network.edges.find((e) => e.id === id);
  if (!edge) return <p className="notice notice-missing">No edge {id} in this network.</p>;
  const source = edge.source.replace("airport:", "");
  const target = edge.target.replace("airport:", "");
  const reverse = network.edges.find((e) => e.source === edge.target && e.target === edge.source);
  return (
    <section className="panel inspector" aria-labelledby="inspector-title" data-inspector={edge.id}>
      <h2 id="inspector-title">Edge {source} to {target}</h2>
      <dl className="facts">
        <div><dt>Type</dt><dd>{edge.type.replace("_", " ")}</dd></div>
        <div><dt>Classification</dt><dd><span className="tag">{edge.classification}</span></dd></div>
        <div><dt>Scheduled flights</dt><dd><Labelled v={edge.parameters.scheduled_flights} /></dd></div>
        <div><dt>Rotation links</dt><dd><Labelled v={edge.parameters.rotation_links} /></dd></div>
      </dl>
      <p className="muted small">
        Rotation links: flights on this route whose aircraft&apos;s next flight is a valid rotation (the next flight leaves from {target}, after this one
        is scheduled to arrive). This is a structure the model builds from the schedule, so it is labelled modelled.
      </p>
      <h3>Evidence</h3>
      <EvidenceList evidence={edge.evidence} />
      <p className="small">
        <Link href={hrefWith(params, { airport: source, edge: null }) + "#details"}>Open {source}</Link> ·{" "}
        <Link href={hrefWith(params, { airport: target, edge: null }) + "#details"}>Open {target}</Link>
        {reverse ? (
          <>
            {" "}· <Link href={hrefWith(params, { edge: reverse.id }) + "#details"}>Reverse direction</Link>
          </>
        ) : null}
      </p>
    </section>
  );
}

function CapacityDependency({ network, iata }: { network: Network; iata: string }) {
  const node = network.nodes.find((n) => n.iata === iata);
  if (!node) return null;
  const dep = node.departure_capacity_dependency;
  return (
    <div className="dependency" data-dependency={dep.type}>
      <h3>Departure capacity dependency</h3>
      <dl className="facts">
        <div><dt>Type</dt><dd>{dep.type.replace(/_/g, " ")}</dd></div>
        <div><dt>Classification</dt><dd><span className="tag">{dep.classification}</span></dd></div>
        <div><dt>Departure rate</dt><dd><Labelled v={dep.parameters.departure_rate_per_hour} /></dd></div>
      </dl>
      <EvidenceList evidence={dep.evidence} />
    </div>
  );
}

function AirportPanel({ detail, network, params }: { detail: AirportDetail; network: Network; params: NetworkParams }) {
  const tails = new Set(detail.departures.map((f) => f.tail).filter((t): t is string => !!t));
  const tailHref = Object.fromEntries([...tails].map((t) => [t, hrefWith(params, { airport: detail.airport, tail: t, edge: null }) + "#tail"]));
  return (
    <section className="panel" aria-labelledby="airport-title" data-airport-panel={detail.airport}>
      <h2 id="airport-title">Airport {detail.airport}</h2>
      <dl className="facts">
        <div><dt>Departures</dt><dd><Labelled v={detail.counts.departures} /></dd></div>
        <div><dt>Arrivals</dt><dd><Labelled v={detail.counts.arrivals} /></dd></div>
        <div><dt>Position-unknown departures</dt><dd data-field="position-unknown"><Labelled v={detail.counts.position_unknown_departures} /></dd></div>
      </dl>
      <CapacityDependency network={network} iata={detail.airport} />
      <h3>Departures</h3>
      {detail.simulated_note ? <ArtifactsMissing detail={detail.simulated_note} path={`/incidents/${detail.incident_id}/network/airport/${detail.airport}`} /> : null}
      <p className="muted small">
        Times are UTC. Observed values are BTS; simulated values are the ground-stop run{detail.runs ? <> (<code>{detail.runs.outage.slice(0, 8)}</code>)</> : null}. Select a tail to see its rotation chain.
      </p>
      <FlightsTable {...toRows(detail.departures)} tailHref={tailHref} simulatedAvailable={detail.runs !== null} />
    </section>
  );
}

const UNDEFINED_TIME = <span className="muted">not in the run</span>;

function TailPanel({ detail }: { detail: TailDetail }) {
  const observed = columnLabelOf(detail.chain.map((f) => f.observed_departure_delay));
  const base = columnLabelOf(detail.chain.map((f) => f.simulated?.no_outage?.departure_delay));
  const outage = columnLabelOf(detail.chain.map((f) => f.simulated?.outage?.departure_delay));
  const comps = columnLabelOf(detail.chain.flatMap((f) => COMPONENTS.map((c) => f.simulated?.outage?.components[c])));
  const delay = (v: { sim_start_utc: string; departure_delay: LabelledValue } | null | undefined, column: string | undefined) =>
    v ? (
      <>
        <time dateTime={v.sim_start_utc} title={v.sim_start_utc}>{formatUtcTime(v.sim_start_utc)}</time> <CellValue v={v.departure_delay} column={column} />
      </>
    ) : (
      UNDEFINED_TIME
    );
  return (
    <section className="panel" id="tail" aria-labelledby="tail-title" data-tail-panel={detail.tail}>
      <h2 id="tail-title">Aircraft {detail.tail}: rotation chain, observed against simulated</h2>
      <div className="table-scroll">
        <table className="chain-table">
          <thead>
            <tr>
              <th scope="col">Flight</th>
              <th scope="col">Scheduled departure</th>
              <th scope="col"><ColumnHeader label={observed} unit="minutes">Observed departure, delay</ColumnHeader></th>
              <th scope="col"><ColumnHeader label={base} unit="minutes">Simulated, no ground stop, delay</ColumnHeader></th>
              <th scope="col"><ColumnHeader label={outage} unit="minutes">Simulated, ground stop, delay</ColumnHeader></th>
              <th scope="col"><ColumnHeader label={comps} unit="minutes">Delay components (ground stop)</ColumnHeader></th>
              <th scope="col">Chain status</th>
            </tr>
          </thead>
          <tbody>
            {detail.chain.map((f) => {
              const out = f.simulated?.outage ?? null;
              const row = toRows([f]).rows[0]!;
              return (
                <tr key={f.flight_id} data-chain-flight={f.flight_id} className={f.position_unknown ? "row-unknown" : undefined}>
                  <th scope="row">
                    <span className="mono">{f.airline}{f.flight_number}</span> <span className="muted small">{f.origin} to {f.dest}</span>
                  </th>
                  <td><time dateTime={f.sched_dep_utc}>{formatUtc(f.sched_dep_utc)}</time></td>
                  <td>
                    {f.actual_dep_utc ? <time dateTime={f.actual_dep_utc}>{formatUtcTime(f.actual_dep_utc)}</time> : <span className="muted">none</span>}{" "}
                    <CellValue v={f.observed_departure_delay} column={observed} />
                  </td>
                  <td>{delay(f.simulated?.no_outage, base)}</td>
                  <td>{delay(out, outage)}</td>
                  <td>
                    {out ? (
                      <ul className="components">
                        {COMPONENTS.map((c) => (
                          <li key={c}>
                            <span className="muted small">{c.replace(/_/g, " ")}</span> {out.components[c] ? <CellValue v={out.components[c]} column={comps} /> : null}
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <span className="muted">none</span>
                    )}
                  </td>
                  <td className="small">
                    {chainText(row)}
                    {f.position_unknown ? <span className="block badge-unknown">position unknown</span> : null}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="muted small">{detail.note}</p>
      {detail.links.length ? (
        <>
          <h3>Rotation links</h3>
          <ul className="links-list">
            {detail.links.map((l: Dependency) => (
              <li key={l.id} className="small">
                <code>{l.source.replace("flight:", "")}</code> to <code>{l.target.replace("flight:", "")}</code>{" "}
                <span className="tag">{l.classification}</span>{" "}
                {l.parameters.min_turnaround_s && typeof l.parameters.min_turnaround_s === "object" ? (
                  <>minimum turnaround <Labelled v={l.parameters.min_turnaround_s} /></>
                ) : null}
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="muted small">No valid rotation links on this tail.</p>
      )}
    </section>
  );
}

function airportRows(model: ViewModel, params: NetworkParams) {
  return [...model.nodes]
    .sort((a, b) => (b.scheduled.value ?? 0) - (a.scheduled.value ?? 0) || a.iata.localeCompare(b.iata))
    .map((n) => ({
      iata: n.iata, href: hrefWith(params, { airport: n.iata, edge: null, tail: null }) + "#details",
      scheduled: n.scheduled, d: n.d, m: n.m, r: n.rv, unknown: n.unknown, cancelled: n.cancelled,
    })); // fmt: skip
}

function edgeRows(model: ViewModel, network: Network, params: NetworkParams) {
  const byId = new Map(network.edges.map((e) => [e.id, e]));
  return [...model.edges]
    .sort((a, b) => b.rotations - a.rotations || a.id.localeCompare(b.id))
    .map((e) => ({
      id: e.id, href: hrefWith(params, { edge: e.id, airport: null, tail: null }) + "#details", source: e.source, target: e.target,
      rotations: byId.get(e.id)!.parameters.rotation_links, flights: byId.get(e.id)!.parameters.scheduled_flights,
    })); // fmt: skip
}

function Graph({ network, data, params }: { network: Network; data: NetworkPageData; params: NetworkParams }) {
  const validation = data.validation?.kind === "ok" ? data.validation.data : null;
  const model = buildModel(network, validation, params);
  return (
    <>
      <Controls params={params} model={model} />
      {data.validation && data.validation.kind !== "ok" ? <Result result={data.validation} ok={() => null} /> : null}
      {data.validation === null && data.validationList.kind !== "ok" ? <Result result={data.validationList} ok={() => null} /> : null}
      <div className="network-layout">
        <NetworkCanvas model={model} params={params} />
        <Legend params={params} />
      </div>
      <p className="muted small">
        {params.view === "reporting"
          ? `Showing the reporting airports${model.reportingSource === "validation" ? " of the baseline validation record" : " (the busiest by scheduled departures; no validation record)"} and the rotation edges among them.`
          : "Showing every airport with a location, and the rotation edges at or above the threshold."}
        {model.unplaced.length ? (
          <>
            {" "}Not placed: {model.unplaced.map((u) => `${u.iata} (${u.note})`).join(", ")}.
          </>
        ) : null}
      </p>
      <AirportTable rows={airportRows(model, params)} initiallyOpen={params.view === "reporting"} />
      <EdgeTable rows={edgeRows(model, network, params)} />
    </>
  );
}

export function NetworkView({ data, params }: { data: NetworkPageData; params: NetworkParams }) {
  return (
    <div className="network">
      <h1>Dependency Network</h1>
      <section className="panel" aria-labelledby="graph-title">
        <h2 id="graph-title">Airports and aircraft rotations, January 11, 2023</h2>
        <Result result={data.network} ok={(network) => <Graph network={network} data={data} params={params} />} />
      </section>
      <div id="details">
        {params.edge && data.network.kind === "ok" ? <EdgeInspector network={data.network.data} id={params.edge} params={params} /> : null}
        {data.airport ? (
          <Result result={data.airport} ok={(detail) => (data.network.kind === "ok" ? <AirportPanel detail={detail} network={data.network.data} params={params} /> : null)} />
        ) : null}
        {data.tail ? (
          <section aria-label={`Aircraft ${params.tail}`}>
            <Result result={data.tail} ok={(detail) => <TailPanel detail={detail} />} />
          </section>
        ) : null}
        {!params.edge && !params.airport && !params.tail ? (
          <p className="muted">Select an airport to see its flights, or an edge to inspect it. From the keyboard, Tab through the airports on the canvas or use the tables.</p>
        ) : null}
      </div>
    </div>
  );
}
