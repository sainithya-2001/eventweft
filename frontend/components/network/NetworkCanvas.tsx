/**
 * The network drawn as SVG on a plain projected canvas. Airports are links (Tab reaches each, Enter opens it), so the
 * canvas works from the keyboard. Edges are links for pointer users; keyboard and screen-reader users reach every edge
 * through the edge table below, so edges are kept out of the tab order.
 */
import { formatValue, unitText } from "@/lib/format";
import { CANVAS, hrefWith, REGION_NAMES, type NetworkParams, type ViewModel, type ViewNode } from "@/lib/network";

function nodeName(n: ViewNode, colour: "D" | "M"): string {
  const v = n.value;
  const valueText = v.value === null ? "undefined" : `${formatValue(v.value, v.unit)} ${unitText(v.unit)}`;
  return (
    `${n.iata}: ${formatValue(n.scheduled.value, "flights")} scheduled departures (observed); ` +
    `${colour} ${valueText} (${colour === "D" ? "attributed (data)" : "attributed (model)"}); ` +
    `${formatValue(n.unknown.value, "flights")} position-unknown departures (modelled)`
  );
}

export function NetworkCanvas({ model, params }: { model: ViewModel; params: NetworkParams }) {
  const selectedAirport = params.airport;
  const selectedEdge = params.edge;
  const showLabels = params.view === "reporting";
  return (
    <figure className="network-figure">
      <svg
        className="network-canvas"
        viewBox={`0 0 ${CANVAS.width} ${CANVAS.height}`}
        role="group"
        aria-label={`Airports placed by latitude and longitude. ${model.nodes.length} airports and ${model.edges.length} rotation edges shown. The same data is in the tables below.`}
      >
        <title>Dependency network</title>
        {model.boxes.map((b) => (
          <g key={b.region} className="region" aria-hidden="true">
            <rect x={b.x + 0.5} y={b.y + 0.5} width={b.w - 1} height={b.h - 1} rx={4} />
            <text x={b.x + 8} y={b.y + 14} className="region-name">
              {REGION_NAMES[b.region]}
            </text>
          </g>
        ))}
        <g className="edges">
          {model.edges.map((e) => {
            const selected = e.id === selectedEdge;
            return (
              <a key={e.id} href={hrefWith(params, { edge: e.id, airport: null, tail: null }) + "#details"} tabIndex={-1} aria-hidden="true">
                <path d={e.path} className={selected ? "edge edge-selected" : "edge"} strokeWidth={selected ? e.width + 1.5 : e.width} data-edge={e.id}>
                  <title>{`${e.source} to ${e.target}: ${e.rotations} rotation links (modelled), ${e.flights} scheduled flights (observed)`}</title>
                </path>
                <path d={e.path} className="edge-hit" />
              </a>
            );
          })}
        </g>
        <g className="nodes">
          {model.nodes.map((n) => {
            const selected = n.iata === selectedAirport;
            const name = nodeName(n, params.colour);
            return (
              <a key={n.iata} href={hrefWith(params, { airport: n.iata, edge: null, tail: null }) + "#details"} aria-label={name} className="node-link" data-node={n.iata}>
                <title>{name}</title>
                <circle cx={n.x} cy={n.y} r={n.r} fill={n.fill} className={selected ? "node node-selected" : n.value.value === null ? "node node-undefined" : "node"} />
                {(showLabels || selected || n.reporting) && n.r > 3 ? (
                  <text x={n.x} y={n.y - n.r - 3} className="node-label" textAnchor="middle">
                    {n.iata}
                  </text>
                ) : null}
              </a>
            );
          })}
        </g>
      </svg>
      <figcaption className="muted small">
        Plain equirectangular projection, no map. Airports outside the contiguous US are in insets. Node size: scheduled departures (observed).
        Edge width: rotation links (modelled). Curves bend to the right of the direction of travel.
      </figcaption>
    </figure>
  );
}
