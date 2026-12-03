"use client";

/**
 * The network drawn as SVG on a plain projected canvas, with the Northeast enlarged beside it.
 *
 * Airports are links (Tab reaches each, Enter opens it). Hovering or focusing an airport shows a card with its exact
 * values and labels, and highlights its edges in orange; the selected airport's edges stay highlighted. Edges are slate
 * and faint otherwise. They are links for pointer users; keyboard and screen-reader users reach every edge through the
 * edge table, so edges are kept out of the tab order. The zoom inset repeats airports already on the main canvas, so its
 * links are kept out of the tab order too.
 */
import { useEffect, useMemo, useRef, useState } from "react";

import { Labelled } from "@/components/Labelled";
import { formatValue, unitText } from "@/lib/format";
import {
  CANVAS,
  hrefWith,
  labelFont,
  mainLabels,
  REGION_NAMES,
  wrapText,
  zoomLabels,
  type LabelPlacement,
  type NetworkParams,
  type ViewEdge,
  type ViewModel,
  type ViewNode,
} from "@/lib/network";

const NAMES = { D: "D: observed excess", M: "M: modelled excess", R: "R: not reproduced" } as const;
const CHIP_TEXT = { D: "attributed (data)", M: "attributed (model)", R: "residual" } as const;

function accessibleName(n: ViewNode, colour: "D" | "M" | "R"): string {
  const v = n.value;
  const valueText = v.value === null ? "undefined" : `${formatValue(v.value, v.unit)} ${unitText(v.unit)}`;
  return (
    `${n.iata}: ${formatValue(n.scheduled.value, "flights")} scheduled departures (observed); ` +
    `${colour} ${valueText} (${CHIP_TEXT[colour]}); ` +
    `${formatValue(n.unknown.value, "flights")} position-unknown departures (modelled)`
  );
}

interface Hover {
  iata: string;
  where: "main" | "zoom";
}

function Label({ iata, p, font }: { iata: string; p: LabelPlacement; font: number }) {
  return (
    <g className="node-label-group" data-label-for={iata}>
      {p.leader ? <line className="leader" x1={p.leader.x1} y1={p.leader.y1} x2={p.leader.x2} y2={p.leader.y2} /> : null}
      <text x={p.x} y={p.y + font * 0.35} className="node-label" textAnchor="middle" style={{ fontSize: `${font}px` }}>
        {iata}
      </text>
    </g>
  );
}

function Card({ node, colour, x, y, width, height }: { node: ViewNode; colour: "D" | "M" | "R"; x: number; y: number; width: number; height: number }) {
  const left = (x / width) * 100;
  const top = (y / height) * 100;
  return (
    <div
      className="hover-card"
      data-hover-card={node.iata}
      aria-hidden="true"
      style={{ left: `${left}%`, top: `${top}%`, transform: `translate(${left > 60 ? "-105%" : "5%"}, ${top > 60 ? "-105%" : "5%"})` }}
    >
      <p className="hover-card-title">{node.iata}</p>
      <p><span className="hover-card-name">{NAMES[colour]} per scheduled departure</span> <Labelled v={node.value} /></p>
      <p><span className="hover-card-name">Scheduled departures</span> <Labelled v={node.scheduled} /></p>
      <p><span className="hover-card-name">Position-unknown departures</span> <Labelled v={node.unknown} /></p>
    </div>
  );
}

const REGION_FONT = 11; // viewBox units, .region-name in globals.css

/** A region name wrapped to its inset box, so it stays inside the box and the canvas. The lines keep their spaces. */
function RegionName({ name, x, width }: { name: string; x: number; width: number }) {
  const lines = wrapText(name, REGION_FONT, width);
  if (lines.length === 1) return <>{name}</>;
  return (
    <>
      {lines.map((line, i) => (
        <tspan key={i} x={i ? x : undefined} dy={i ? "1.15em" : undefined}>
          {i < lines.length - 1 ? `${line} ` : line}
        </tspan>
      ))}
    </>
  );
}

function edgeClass(e: ViewEdge, active: string | null, selectedEdge: string | null): string {
  if (e.id === selectedEdge) return "edge edge-selected";
  if (active && (e.source === active || e.target === active)) return "edge edge-active";
  return "edge";
}

function ordered<T extends ViewEdge>(edges: T[], active: string | null, selectedEdge: string | null): T[] {
  const lit = (e: T) => e.id === selectedEdge || (active !== null && (e.source === active || e.target === active));
  return [...edges.filter((e) => !lit(e)), ...edges.filter(lit)]; // highlighted edges on top
}

export function NetworkCanvas({ model, params }: { model: ViewModel; params: NetworkParams }) {
  const [hover, setHover] = useState<Hover | null>(null);
  const active = hover?.iata ?? params.airport;
  const byIata = new Map(model.nodes.map((n) => [n.iata, n]));
  const hovered = hover ? byIata.get(hover.iata) ?? null : null;
  const nodeHref = (iata: string) => hrefWith(params, { airport: iata, edge: null, tail: null }) + "#details";
  const edgeHref = (id: string) => hrefWith(params, { edge: id, airport: null, tail: null }) + "#details";
  const zoom = model.zoom;
  const zoomNode = hover?.where === "zoom" && zoom ? zoom.nodes.find((n) => n.iata === hover.iata) ?? null : null;

  // Both canvases scale to their containers. Measure them, and size the codes so they stay at least 11 CSS px.
  const hasZoom = zoom !== null;
  const mainRef = useRef<SVGSVGElement>(null);
  const zoomRef = useRef<SVGSVGElement>(null);
  const [widths, setWidths] = useState<{ main: number | null; zoom: number | null }>({ main: null, zoom: null });
  useEffect(() => {
    if (typeof ResizeObserver === "undefined") return;
    const measure = () => {
      const w = (el: SVGSVGElement | null) => (el ? el.getBoundingClientRect().width || null : null);
      setWidths((old) => {
        const next = { main: w(mainRef.current), zoom: w(zoomRef.current) };
        return next.main === old.main && next.zoom === old.zoom ? old : next;
      });
    };
    const observer = new ResizeObserver(measure);
    for (const el of [mainRef.current, zoomRef.current]) if (el) observer.observe(el);
    measure();
    return () => observer.disconnect();
  }, [hasZoom]);
  const mainFont = labelFont("main", widths.main);
  const zoomFont = labelFont("zoom", widths.zoom);
  const labels = useMemo(() => (mainFont === model.labelFont ? model.labels : mainLabels(model, mainFont)), [model, mainFont]);
  const zLabels = useMemo(() => (!zoom ? {} : zoomFont === zoom.labelFont ? zoom.labels : zoomLabels(zoom, zoomFont)), [zoom, zoomFont]);

  return (
    <div className="canvas-row">
      <figure className="network-figure">
        <div className="canvas-wrap">
          <svg
            ref={mainRef}
            className="network-canvas"
            data-label-font={mainFont}
            data-rendered-width={widths.main ?? undefined}
            viewBox={`0 0 ${CANVAS.width} ${CANVAS.height}`}
            role="group"
            aria-label={`Airports placed by latitude and longitude. ${model.nodes.length} airports and ${model.edges.length} rotation edges shown. The same data is in the tables below.`}
          >
            <title>Dependency network</title>
            {model.boxes.map((b) => (
              <g key={b.region} className="region" aria-hidden="true">
                <rect x={b.x + 0.5} y={b.y + 0.5} width={b.w - 1} height={b.h - 1} rx={4} />
                <text x={b.x + 8} y={b.y + 14} className="region-name">
                  <RegionName name={REGION_NAMES[b.region]} x={b.x + 8} width={b.w - 16} />
                </text>
              </g>
            ))}
            {zoom ? (
              <g className="zoom-outline" aria-hidden="true">
                {/* Named by the inset beside or below the canvas; a caption here would run off the canvas's right edge. */}
                <rect x={zoom.outline.x} y={zoom.outline.y} width={zoom.outline.w} height={zoom.outline.h} rx={3}>
                  <title>{`${zoom.name}: enlarged in the inset`}</title>
                </rect>
              </g>
            ) : null}
            <g className="edges">
              {ordered(model.edges, active, params.edge).map((e) => (
                <a key={e.id} href={edgeHref(e.id)} tabIndex={-1} aria-hidden="true">
                  <path d={e.path} className={edgeClass(e, active, params.edge)} strokeWidth={e.id === params.edge ? e.width + 1.5 : e.width} data-edge={e.id}>
                    <title>{`${e.source} to ${e.target}: ${e.rotations} rotation links (modelled), ${e.flights} scheduled flights (observed)`}</title>
                  </path>
                  <path d={e.path} className="edge-hit" />
                </a>
              ))}
            </g>
            <g className="nodes">
              {model.nodes.map((n) => (
                <a
                  key={n.iata}
                  href={nodeHref(n.iata)}
                  aria-label={accessibleName(n, params.colour)}
                  className="node-link"
                  data-node={n.iata}
                  onMouseEnter={() => setHover({ iata: n.iata, where: "main" })}
                  onMouseLeave={() => setHover(null)}
                  onFocus={() => setHover({ iata: n.iata, where: "main" })}
                  onBlur={() => setHover(null)}
                >
                  <circle
                    cx={n.x}
                    cy={n.y}
                    r={n.r}
                    fill={n.fill}
                    className={n.iata === params.airport ? "node node-selected" : n.value.value === null ? "node node-undefined" : "node"}
                  />
                </a>
              ))}
            </g>
            <g className="labels" aria-hidden="true">
              {Object.entries(labels).map(([iata, p]) => (
                <Label key={iata} iata={iata} p={p} font={mainFont} />
              ))}
            </g>
          </svg>
          {hovered && hover?.where === "main" ? <Card node={hovered} colour={params.colour} x={hovered.x} y={hovered.y} width={CANVAS.width} height={CANVAS.height} /> : null}
        </div>
        <figcaption className="muted small">
          Plain equirectangular projection, no map. Airports outside the contiguous US are in insets. Node size: scheduled departures (observed). Edge width:
          rotation links (modelled); hover or select an airport to highlight its edges. Labels that would overlap are moved out with a leader line, or left
          to the hover card and the tables.
        </figcaption>
      </figure>
      {zoom ? (
        <figure className="zoom-figure" data-zoom={zoom.name}>
          <div className="canvas-wrap">
            <svg ref={zoomRef} className="network-canvas zoom-canvas" data-label-font={zoomFont} data-rendered-width={widths.zoom ?? undefined} viewBox={`0 0 ${zoom.width} ${zoom.height}`} aria-hidden="true">
              <text x={8} y={14} className="region-name">
                {zoom.name}, enlarged
              </text>
              <g className="edges">
                {ordered(zoom.edges, active, params.edge).map((e) => (
                  <a key={e.id} href={edgeHref(e.id)} tabIndex={-1}>
                    <path d={e.zpath} className={edgeClass(e, active, params.edge)} strokeWidth={e.zwidth} data-zoom-edge={e.id} />
                    <path d={e.zpath} className="edge-hit" />
                  </a>
                ))}
              </g>
              <g className="nodes">
                {zoom.nodes.map((n) => (
                  <a
                    key={n.iata}
                    href={nodeHref(n.iata)}
                    tabIndex={-1}
                    data-zoom-node={n.iata}
                    onMouseEnter={() => setHover({ iata: n.iata, where: "zoom" })}
                    onMouseLeave={() => setHover(null)}
                  >
                    <circle cx={n.zx} cy={n.zy} r={n.zr} fill={n.fill} className={n.iata === params.airport ? "node node-selected" : n.value.value === null ? "node node-undefined" : "node"} />
                  </a>
                ))}
              </g>
              <g className="labels">
                {Object.entries(zLabels).map(([iata, p]) => (
                  <Label key={iata} iata={iata} p={p} font={zoomFont} />
                ))}
              </g>
            </svg>
            {zoomNode ? <Card node={zoomNode} colour={params.colour} x={zoomNode.zx} y={zoomNode.zy} width={zoom.width} height={zoom.height} /> : null}
          </div>
          <figcaption className="muted small">{zoom.name}: Washington to Boston, enlarged. The same airports are on the main canvas.</figcaption>
        </figure>
      ) : null}
    </div>
  );
}
