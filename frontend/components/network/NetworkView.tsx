/**
 * Dependency Network (requirements 11.3 and 11.4, design 10.3): the airport graph, the drill-down from an airport to its
 * flights and to one aircraft's rotation chain, the edge inspector, position-unknown flags, and a text alternative.
 */
import Link from "next/link";

import { Labelled, LabelledRange } from "@/components/Labelled";
import { AirportTable, EdgeTable } from "@/components/network/DataTables";
import { FlightsTable } from "@/components/network/FlightsTable";
import { NetworkCanvas } from "@/components/network/NetworkCanvas";
import { ArtifactsMissing, Result } from "@/components/Notice";
import { chainText, COMPONENTS, toRows } from "@/lib/flights";
import { formatUtc, formatUtcTime } from "@/lib/format";
import {
  BINS,
  buildModel,
  hrefWith,
  UNDEFINED_FILL,
  type AirportDetail,
  type Dependency,
  type Evidence,
  type Network,
  type NetworkPageData,
  type NetworkParams,
  type TailDetail,
  type ViewModel,
} from "@/lib/network";
import type { LabelledValue } from "@/lib/types";

const PER_DEPARTURE = "minutes per scheduled departure";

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
        <Link className="toggle-button" aria-current={params.colour === "D" ? "true" : undefined} href={hrefWith(params, { colour: "D" })}>
          Colour by D
        </Link>
        <Link className="toggle-button" aria-current={params.colour === "M" ? "true" : undefined} href={hrefWith(params, { colour: "M" })}>
          Colour by M
        </Link>
      </div>
      {params.view === "all" ? (
        <form className="threshold" action="/network" method="get">
          <input type="hidden" name="view" value="all" />
          {params.colour !== "D" ? <input type="hidden" name="colour" value={params.colour} /> : null}
          <label>
            Hide edges with fewer rotation links than{" "}
            <input type="number" name="threshold" min={1} max={1000} defaultValue={params.threshold} />
          </label>{" "}
          <button type="submit">Apply</button>
          <span className="muted small block">
            {model.hiddenBelowThreshold} edges hidden below the threshold.
          </span>
        </form>
      ) : null}
    </div>
  );
}

function Legend({ params }: { params: NetworkParams }) {
  const label = params.colour === "D" ? "attributed_data" : "attributed_model";
  const name = params.colour === "D" ? "D: observed excess" : "M: modelled excess";
  return (
    <section className="network-legend" aria-labelledby="legend-title">
      <h3 id="legend-title">Node colour: {name} per scheduled departure, over the summary window</h3>
      <ul>
        {BINS.map((b, i) => (
          <li key={i} data-bin={i}>
            <span className="swatch" style={{ backgroundColor: b.colour }} aria-hidden="true" />
            <LabelledRange lo={b.lo} hi={b.hi} label={label} unit={PER_DEPARTURE} />
          </li>
        ))}
        <li data-bin="undefined">
          <span className="swatch swatch-undefined" style={{ backgroundColor: UNDEFINED_FILL }} aria-hidden="true" />
          <span className="labelled-value labelled-undefined">undefined</span> <span className="muted small">no scheduled departure in the window, or no validation record</span>
        </li>
      </ul>
      <p className="muted small">The bins are the same for D and M, so the two colourings can be compared.</p>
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

function SimCell({ v }: { v: { sim_start_utc: string; departure_delay: LabelledValue } | null }) {
  if (!v) return <span className="muted">not in the run</span>;
  return (
    <>
      <time dateTime={v.sim_start_utc} title={v.sim_start_utc}>{formatUtcTime(v.sim_start_utc)}</time> <Labelled v={v.departure_delay} />
    </>
  );
}

function TailPanel({ detail }: { detail: TailDetail }) {
  return (
    <section className="panel" id="tail" aria-labelledby="tail-title" data-tail-panel={detail.tail}>
      <h2 id="tail-title">Aircraft {detail.tail}: rotation chain, observed against simulated</h2>
      <div className="table-scroll">
        <table className="chain-table">
          <thead>
            <tr>
              <th scope="col">Flight</th>
              <th scope="col">Scheduled departure</th>
              <th scope="col">Observed departure</th>
              <th scope="col">Simulated, no ground stop</th>
              <th scope="col">Simulated, ground stop</th>
              <th scope="col">Delay components (ground stop)</th>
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
                    <Labelled v={f.observed_departure_delay} />
                  </td>
                  <td><SimCell v={f.simulated?.no_outage ?? null} /></td>
                  <td><SimCell v={out} /></td>
                  <td>
                    {out ? (
                      <ul className="components">
                        {COMPONENTS.map((c) => (
                          <li key={c}><span className="muted small">{c.replace(/_/g, " ")}</span> {out.components[c] ? <Labelled v={out.components[c]} /> : null}</li>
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
      scheduled: n.scheduled, d: n.d, m: n.m, unknown: n.unknown, cancelled: n.cancelled,
    })); // fmt: skip
}

function edgeRows(model: ViewModel, params: NetworkParams) {
  return [...model.edges]
    .sort((a, b) => b.rotations - a.rotations || a.id.localeCompare(b.id))
    .map((e) => ({ id: e.id, href: hrefWith(params, { edge: e.id, airport: null, tail: null }) + "#details", source: e.source, target: e.target, rotations: e.rotations, flights: e.flights }));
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
      <EdgeTable
        rows={edgeRows(model, params)}
        rotationLabel={network.edges[0]?.parameters.rotation_links.label ?? "modelled"}
        flightLabel={network.edges[0]?.parameters.scheduled_flights.label ?? "observed"}
      />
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
