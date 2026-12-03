"use client";

/**
 * The text alternative to the canvas: the airports and the edges shown, as tables. Each table opens with a button and
 * renders its rows only when open, so a large table does not weigh on the page until someone asks for it. Each numeric
 * column carries its label once, in the header.
 */
import Link from "next/link";
import { useState, type ReactNode } from "react";

import { CellValue, ColumnHeader } from "@/components/Labelled";
import { columnLabelOf } from "@/lib/labels";
import type { LabelledValue } from "@/lib/types";

export interface AirportRow {
  iata: string;
  href: string;
  scheduled: LabelledValue;
  d: LabelledValue;
  m: LabelledValue;
  r: LabelledValue;
  unknown: LabelledValue;
  cancelled: LabelledValue;
}

export interface EdgeRow {
  id: string;
  href: string;
  source: string;
  target: string;
  rotations: LabelledValue;
  flights: LabelledValue;
}

function Expandable({ id, text, initiallyOpen, children }: { id: string; text: string; initiallyOpen: boolean; children: () => ReactNode }) {
  const [open, setOpen] = useState(initiallyOpen);
  return (
    <div className="text-alternative">
      <button type="button" className="expand-button" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
        {open ? `Hide ${text}` : `Show ${text}`}
      </button>
      <div id={id} hidden={!open}>
        {open ? children() : null}
      </div>
    </div>
  );
}

type AirportColumn = "scheduled" | "d" | "m" | "r" | "unknown" | "cancelled";
const AIRPORT_COLUMNS: { key: AirportColumn; text: string }[] = [
  { key: "scheduled", text: "Scheduled departures" },
  { key: "d", text: "D per scheduled departure" },
  { key: "m", text: "M per scheduled departure" },
  { key: "r", text: "R per scheduled departure" },
  { key: "unknown", text: "Position-unknown departures" },
  { key: "cancelled", text: "Cancelled departures" },
];

export function AirportTable({ rows, initiallyOpen }: { rows: AirportRow[]; initiallyOpen: boolean }) {
  const labels = Object.fromEntries(AIRPORT_COLUMNS.map((c) => [c.key, columnLabelOf(rows.map((r) => r[c.key]))])) as Record<AirportColumn, string | undefined>;
  const units = Object.fromEntries(AIRPORT_COLUMNS.map((c) => [c.key, rows.find((r) => r[c.key].unit)?.[c.key].unit])) as Record<AirportColumn, string | undefined>;
  return (
    <Expandable id="airport-table" text="the airports as a table" initiallyOpen={initiallyOpen}>
      {() => (
        <div className="table-scroll">
          <table className="airports-table">
            <thead>
              <tr>
                <th scope="col">Airport</th>
                {AIRPORT_COLUMNS.map((c) => (
                  <th scope="col" key={c.key}>
                    <ColumnHeader label={labels[c.key]} unit={units[c.key]}>{c.text}</ColumnHeader>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((n) => (
                <tr key={n.iata} data-airport-row={n.iata}>
                  <th scope="row"><Link href={n.href}>{n.iata}</Link></th>
                  {AIRPORT_COLUMNS.map((c) => (
                    <td key={c.key}><CellValue v={n[c.key]} column={labels[c.key]} /></td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Expandable>
  );
}

export function EdgeTable({ rows }: { rows: EdgeRow[] }) {
  const rotationLabel = columnLabelOf(rows.map((r) => r.rotations));
  const flightLabel = columnLabelOf(rows.map((r) => r.flights));
  return (
    <Expandable id="edge-table" text="the edges as a table" initiallyOpen={false}>
      {() => (
        <div className="table-scroll">
          <table className="edges-table">
            <thead>
              <tr>
                <th scope="col">Edge</th>
                <th scope="col"><ColumnHeader label={rotationLabel} unit="links">Rotation links</ColumnHeader></th>
                <th scope="col"><ColumnHeader label={flightLabel} unit="flights">Scheduled flights</ColumnHeader></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((e) => (
                <tr key={e.id} data-edge-row={e.id}>
                  <th scope="row"><Link href={e.href}>{e.source} to {e.target}</Link></th>
                  <td><CellValue v={e.rotations} column={rotationLabel} /></td>
                  <td><CellValue v={e.flights} column={flightLabel} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Expandable>
  );
}
