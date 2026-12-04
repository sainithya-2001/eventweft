/**
 * The picker: an airport, then one of its departures. The departures are the Dependency Network drill-down's list for that
 * airport (the same response). Plain GET forms, so it works without client code and every choice is a link.
 */
import Link from "next/link";

import { formatUtcTime } from "@/lib/format";
import { DEFAULTS, hrefWith, type AirportDetail, type Flight, type Network } from "@/lib/network";

const ms = (iso: string) => new Date(iso).getTime();

export function departureText(f: Flight): string {
  const status = f.fate === "simulated" ? "" : `, ${f.fate}`;
  return `${f.airline}${f.flight_number} to ${f.dest}, ${formatUtcTime(f.sched_dep_utc)}, ${f.tail ?? "no tail"}${status}`;
}

export function sortedDepartures(detail: AirportDetail): Flight[] {
  return [...detail.departures].sort((a, b) => ms(a.sched_dep_utc) - ms(b.sched_dep_utc) || a.flight_id.localeCompare(b.flight_id));
}

interface Props {
  network: Network | null;
  airport: string;
  detail: AirportDetail | null;
  flightId: string | null;
  tail: string | null;
  /** Whether the flight shown is the default one; if not, the picker links back to it. */
  showingDefault: boolean;
}

export function TracePicker({ network, airport, detail, flightId, tail, showingDefault }: Props) {
  const airports = network ? [...network.nodes].map((n) => n.iata).sort() : [airport];
  const departures = detail ? sortedDepartures(detail) : [];
  return (
    <section className="trace-picker" aria-labelledby="trace-picker-title" data-testid="trace-picker">
      <h2 id="trace-picker-title">Pick a flight</h2>
      <form action="/trace" method="get" className="trace-form" aria-label="Choose an airport">
        <label htmlFor="trace-airport">Airport</label>
        <select id="trace-airport" name="airport" defaultValue={airport}>
          {airports.map((a) => (
            <option key={a} value={a}>{a}</option>
          ))}
        </select>
        <button type="submit">Show departures</button>
      </form>
      {departures.length ? (
        <form action="/trace" method="get" className="trace-form" aria-label="Choose a departure">
          <input type="hidden" name="airport" value={airport} />
          <label htmlFor="trace-flight">Departure from {airport}</label>
          <select id="trace-flight" name="flight" defaultValue={flightId ?? ""}>
            <option value="" disabled>Choose a departure</option>
            {departures.map((f) => (
              <option key={f.flight_id} value={f.flight_id}>{departureText(f)}</option>
            ))}
          </select>
          <button type="submit">Trace this flight</button>
        </form>
      ) : null}
      <p className="muted small">
        The departures are the Dependency Network drill-down&apos;s list for this airport.{" "}
        <Link href={hrefWith(DEFAULTS, { airport, ...(tail ? { tail } : {}) }) + "#details"}>
          Open {airport}{tail ? <> and <span className="ident">{tail}</span></> : null} in the drill-down
        </Link>
        {showingDefault ? null : (
          <>
            {" "}
            <Link href="/trace">Show the default flight</Link>
          </>
        )}
      </p>
    </section>
  );
}
