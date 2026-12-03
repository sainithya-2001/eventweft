"use client";

/**
 * An airport's departures, sortable by any column, a page at a time. Each numeric column carries its label once, in the
 * header. Simulated values come from the run results; when they are not in this checkout the cells say so.
 */
import { useMemo, useState } from "react";

import { CellValue, LabelChip } from "@/components/Labelled";
import { chainText, compareRows, COMPONENTS, value, type FlightRow, type SortKey, type Templates } from "@/lib/flights";
import { formatUtcTime, unitText } from "@/lib/format";

const PAGE = 50;

type Kind = "observed" | "delay" | "component" | null;
const COLUMNS: { key: SortKey; text: string; kind: Kind }[] = [
  { key: "flight", text: "Flight", kind: null },
  { key: "tail", text: "Tail", kind: null },
  { key: "sched", text: "Scheduled departure", kind: null },
  { key: "observed", text: "Observed departure, delay", kind: "observed" },
  { key: "simulated", text: "Simulated departure (ground stop), delay", kind: "delay" },
  { key: "pre_t0_backlog", text: "Pre-T0 backlog", kind: "component" },
  { key: "rotation_wait", text: "Rotation wait", kind: "component" },
  { key: "outage_hold", text: "Outage hold", kind: "component" },
  { key: "capacity_queue", text: "Capacity queue", kind: "component" },
  { key: "status", text: "Chain status", kind: null },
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
  const column = (kind: Kind) => (kind ? templates[kind] : null);
  return (
    <div className="flights">
      <div className="table-scroll">
        <table className="flights-table">
          <caption className="sr-only">Departures. Select a column heading to sort. Each numeric column states its label in the heading.</caption>
          <thead>
            <tr>
              {COLUMNS.map((c) => {
                const t = column(c.kind);
                return (
                  <th key={c.key} scope="col" aria-sort={c.key === key ? (dir === 1 ? "ascending" : "descending") : "none"} data-column-label={t?.label}>
                    <button type="button" className="sort-button" onClick={() => sortBy(c.key)}>
                      {c.text}
                      {t?.unit ? ` (${unitText(t.unit)})` : ""}
                      <span aria-hidden="true">{c.key === key ? (dir === 1 ? " \u2191" : " \u2193") : ""}</span>
                    </button>
                    {t ? (
                      <>
                        {" "}
                        <LabelChip label={t.label} />
                      </>
                    ) : null}
                  </th>
                );
              })}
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
                  <Time iso={r.actual} /> <CellValue v={value(templates.observed, r.observed)} column={templates.observed.label} />
                </td>
                <td>
                  {r.sim ? (
                    <>
                      <Time iso={r.sim.start} /> <CellValue v={value(templates.delay, r.sim.delay)} column={templates.delay.label} />
                      {r.sim.fixed ? <span className="block muted small">departed before T0: observed time kept</span> : null}
                    </>
                  ) : (
                    <span className="muted">{simulatedAvailable ? "not in the run" : "not available"}</span>
                  )}
                </td>
                {COMPONENTS.map((c, i) => (
                  <td key={c}>
                    {r.sim ? <CellValue v={value(templates.component, r.sim.components[i] ?? null)} column={templates.component.label} /> : <span className="muted">{missing}</span>}
                  </td>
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
