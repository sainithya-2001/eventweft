"use client";

/**
 * The text alternative to the canvas: the airports and the edges shown, as tables. Each table opens with a button and
 * renders its rows only when open, so a large table does not weigh on the page until someone asks for it.
 */
import Link from "next/link";
import { useState, type ReactNode } from "react";

import { Labelled } from "@/components/Labelled";
import type { LabelledValue } from "@/lib/types";

export interface AirportRow {
  iata: string;
  href: string;
  scheduled: LabelledValue;
  d: LabelledValue;
  m: LabelledValue;
  unknown: LabelledValue;
  cancelled: LabelledValue;
}

export interface EdgeRow {
  id: string;
  href: string;
  source: string;
  target: string;
  rotations: number;
  flights: number;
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

export function AirportTable({ rows, initiallyOpen }: { rows: AirportRow[]; initiallyOpen: boolean }) {
  return (
    <Expandable id="airport-table" text="the airports as a table" initiallyOpen={initiallyOpen}>
      {() => (
        <div className="table-scroll">
          <table className="airports-table">
            <thead>
              <tr>
                <th scope="col">Airport</th>
                <th scope="col">Scheduled departures</th>
                <th scope="col">D per scheduled departure</th>
                <th scope="col">M per scheduled departure</th>
                <th scope="col">Position-unknown departures</th>
                <th scope="col">Cancelled departures</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((n) => (
                <tr key={n.iata} data-airport-row={n.iata}>
                  <th scope="row"><Link href={n.href}>{n.iata}</Link></th>
                  <td><Labelled v={n.scheduled} /></td>
                  <td><Labelled v={n.d} hideUnit /></td>
                  <td><Labelled v={n.m} hideUnit /></td>
                  <td><Labelled v={n.unknown} /></td>
                  <td><Labelled v={n.cancelled} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Expandable>
  );
}

export function EdgeTable({ rows, rotationLabel, flightLabel }: { rows: EdgeRow[]; rotationLabel: string; flightLabel: string }) {
  return (
    <Expandable id="edge-table" text="the edges as a table" initiallyOpen={false}>
      {() => (
        <div className="table-scroll">
          <table className="edges-table">
            <thead>
              <tr>
                <th scope="col">Edge</th>
                <th scope="col">Rotation links</th>
                <th scope="col">Scheduled flights</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((e) => (
                <tr key={e.id} data-edge-row={e.id}>
                  <th scope="row"><Link href={e.href}>{e.source} to {e.target}</Link></th>
                  <td><Labelled v={{ value: e.rotations, label: rotationLabel, unit: "links" }} /></td>
                  <td><Labelled v={{ value: e.flights, label: flightLabel, unit: "flights" }} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Expandable>
  );
}
