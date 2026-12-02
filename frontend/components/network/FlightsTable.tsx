"use client";

/**
 * An airport's departures, sortable by any column, a page at a time. Simulated values come from the run results; when
 * they are not in this checkout the cells say so.
 */
import { useMemo, useState } from "react";

import { Labelled } from "@/components/Labelled";
import { chainText, compareRows, COMPONENTS, value, type FlightRow, type SortKey, type Templates } from "@/lib/flights";
import { formatUtcTime } from "@/lib/format";

const PAGE = 50;

const COLUMNS: { key: SortKey; text: string }[] = [
  { key: "flight", text: "Flight" },
  { key: "tail", text: "Tail" },
  { key: "sched", text: "Scheduled departure" },
  { key: "observed", text: "Observed departure" },
  { key: "simulated", text: "Simulated departure (ground stop)" },
  { key: "pre_t0_backlog", text: "Pre-T0 backlog" },
  { key: "rotation_wait", text: "Rotation wait" },
  { key: "outage_hold", text: "Outage hold" },
  { key: "capacity_queue", text: "Capacity queue" },
  { key: "status", text: "Chain status" },
];

function Time({ iso }: { iso: string | null }) {
  if (!iso) return <span className="muted">none</span>;
  return <time dateTime={iso} title={iso}>{formatUtcTime(iso)}</time>;
}

interface Props {
  rows: FlightRow[];
  templates: Templates | null;
  tailHref: Record<string, string>;
  simulatedAvailable: boolean;
}

export function FlightsTable({ rows, templates, tailHref, simulatedAvailable }: Props) {
  const [key, setKey] = useState<SortKey>("sched");
  const [dir, setDir] = useState<1 | -1>(1);
  const [page, setPage] = useState(0);
  const sorted = useMemo(() => [...rows].sort((a, b) => compareRows(a, b, key, dir)), [rows, key, dir]);
  const pages = Math.max(1, Math.ceil(sorted.length / PAGE));
  const shown = sorted.slice(page * PAGE, page * PAGE + PAGE);
  const missing = simulatedAvailable ? "none" : "not available";
  const sortBy = (k: SortKey) => {
    if (k === key) setDir(dir === 1 ? -1 : 1);
    else {
      setKey(k);
      setDir(1);
    }
    setPage(0);
  };
  if (!templates) return <p className="muted">No departures.</p>;
  return (
    <div className="flights">
      <div className="table-scroll">
        <table className="flights-table">
          <caption className="sr-only">Departures. Select a column heading to sort.</caption>
          <thead>
            <tr>
              {COLUMNS.map((c) => (
                <th key={c.key} scope="col" aria-sort={c.key === key ? (dir === 1 ? "ascending" : "descending") : "none"}>
                  <button type="button" className="sort-button" onClick={() => sortBy(c.key)}>
                    {c.text}
                    <span aria-hidden="true">{c.key === key ? (dir === 1 ? " \u2191" : " \u2193") : ""}</span>
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((r) => (
              <tr key={r.id} data-flight={r.id} className={r.unknown ? "row-unknown" : undefined}>
                <th scope="row">
                  <span className="mono">{r.flight}</span>
                  <span className="block muted small">{r.route}</span>
                </th>
                <td>{r.tail && tailHref[r.tail] ? <a href={tailHref[r.tail]}>{r.tail}</a> : <span className="muted">none</span>}</td>
                <td><Time iso={r.sched} /></td>
                <td>
                  <Time iso={r.actual} /> <Labelled v={value(templates.observed, r.observed)} />
                </td>
                <td>
                  {r.sim ? (
                    <>
                      <Time iso={r.sim.start} /> <Labelled v={value(templates.delay, r.sim.delay)} />
                      {r.sim.fixed ? <span className="block muted small">departed before T0: observed time kept</span> : null}
                    </>
                  ) : (
                    <span className="muted">{simulatedAvailable ? "not in the run" : "not available"}</span>
                  )}
                </td>
                {COMPONENTS.map((c, i) => (
                  <td key={c}>{r.sim ? <Labelled v={value(templates.component, r.sim.components[i] ?? null)} /> : <span className="muted">{missing}</span>}</td>
                ))}
                <td className="small">
                  {chainText(r)}
                  {r.unknown ? <span className="block badge-unknown">position unknown</span> : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="pager" role="group" aria-label="Pages">
        <button type="button" onClick={() => setPage(Math.max(0, page - 1))} disabled={page === 0}>
          Previous
        </button>
        <span className="muted small">
          Page {page + 1} of {pages}
        </span>
        <button type="button" onClick={() => setPage(Math.min(pages - 1, page + 1))} disabled={page >= pages - 1}>
          Next
        </button>
      </div>
    </div>
  );
}
