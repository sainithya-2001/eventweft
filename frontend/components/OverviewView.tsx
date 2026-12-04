/**
 * Incident Overview (requirement 11.1, design 10.1): the incident, the one-line result, the baseline headline, all
 * declared variants, the key sources and events, and links to the other views.
 */
import Link from "next/link";

import { BaselineHeadline } from "@/components/BaselineHeadline";
import { OverviewHero } from "@/components/OverviewHero";
import { CellValue, ColumnHeader, Labelled, LabelLegend } from "@/components/Labelled";
import { Result } from "@/components/Notice";
import { Timeline } from "@/components/Timeline";
import { formatEastern, formatLongDate, formatShortUtc, formatUtcTime } from "@/lib/format";
import { baselineOf, neverRecovered, reproducedShare } from "@/lib/headline";
import { heroOf, orderSources } from "@/lib/hero";
import { columnLabelOf } from "@/lib/labels";
import type { ApiResult } from "@/lib/api";
import type { OverviewData } from "@/lib/overview";
import { METRIC_NAMES, type Incident, type Source, type ValidationList, type ValidationSummary } from "@/lib/types";

/** "The frozen model reproduces X% of the observed excess delay after the ground stop (M … vs D … min, E …%). …" */
function ResultBanner({ incident, validation }: { incident: Incident; validation: ValidationList }) {
  const baseline = baselineOf(validation.records);
  if (!baseline) return null;
  const position = baseline.positions.included;
  const h = position.headline.total_excess_departure_delay_minutes;
  const end = incident.summary_window_utc?.end;
  const model = incident.config_state === "frozen" ? "The frozen model" : "The model";
  return (
    <p className="result-banner" data-testid="result-banner">
      {model} reproduces <Labelled v={reproducedShare(position)} hideUnit /> of the observed excess delay after the ground stop{" "}
      <span className="nowrap">
        (M <Labelled v={h.M} />
      </span>{" "}
      vs D <Labelled v={h.D} />, E <Labelled v={h.percentage_error} hideUnit />).{" "}
      {neverRecovered(position) ? (
        <>Not recovered by {end ? formatUtcTime(end) : "the end of the summary window"}.</>
      ) : (
        <>See the recovery hours below.</>
      )}
    </p>
  );
}

function IncidentHeader({ incident, validation }: { incident: Incident; validation: ApiResult<ValidationList> }) {
  const window = incident.summary_window_utc;
  const sel = incident.ground_stop.selected;
  return (
    <header className="panel incident-header">
      <p className="eyebrow">Incident {incident.id}</p>
      <h1>{incident.title}</h1>
      {validation.kind === "ok" ? <ResultBanner incident={incident} validation={validation.data} /> : null}
      <dl className="facts">
        <div>
          <dt>Date</dt>
          <dd>
            <time dateTime={incident.date}>{formatLongDate(incident.date)}</time>
          </dd>
        </div>
        <div>
          <dt>Summary window (UTC)</dt>
          <dd className="nowrap" data-testid="summary-window" title={window ? `${window.start}/${window.end}` : undefined}>
            {window ? `${formatShortUtc(window.start)} \u2192 ${formatShortUtc(window.end)}` : "not set"}
          </dd>
        </div>
        <div>
          <dt>Selected ground stop (UTC)</dt>
          <dd>
            {sel.start_utc && sel.end_utc ? (
              <>
                <time dateTime={sel.start_utc} title={formatEastern(sel.start_utc)}>{formatUtcTime(sel.start_utc)}</time> to{" "}
                <time dateTime={sel.end_utc} title={formatEastern(sel.end_utc)}>{formatUtcTime(sel.end_utc)}</time>{" "}
                <span className="tag" title="Evidence classification of the selected times">{sel.classification}</span>
              </>
            ) : (
              "not selected"
            )}
          </dd>
        </div>
        <div>
          <dt>Configuration</dt>
          <dd>
            <span className="tag">{incident.config_state}</span>
          </dd>
        </div>
      </dl>
      {sel.rationale ? <p className="rationale">Why these times: {sel.rationale}</p> : null}
      <p className="muted small">
        Observed excess before the window opens (the overnight NOTAM failure) is outside the modelled window and is not in these totals.
      </p>
    </header>
  );
}

const VARIANT_COLUMNS = [
  { key: "D", text: "D" },
  { key: "M", text: "M" },
  { key: "E", text: "E" },
  { key: "R", text: "R" },
  { key: "percentage_error", text: "Percentage error" },
] as const;

function VariantsTable({ records }: { records: ValidationSummary[] }) {
  const metric = "total_excess_departure_delay_minutes";
  const values = (key: (typeof VARIANT_COLUMNS)[number]["key"]) => records.map((r) => r.positions.included.headline[metric][key]);
  const columns = VARIANT_COLUMNS.map((c) => ({ ...c, label: columnLabelOf(values(c.key)), unit: values(c.key).find((v) => v.unit)?.unit }));
  return (
    <div className="table-scroll">
    <table className="variants">
      <caption>
        Every declared sensitivity variant, all eligible flights, {METRIC_NAMES[metric]}. Fixed order; not ranked.
      </caption>
      <thead>
        <tr>
          <th scope="col">Variant</th>
          {columns.map((c) => (
            <th scope="col" key={c.key}>
              <ColumnHeader label={c.label} unit={c.unit}>{c.text}</ColumnHeader>
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {records.map((r) => {
          const h = r.positions.included.headline[metric];
          return (
            <tr key={r.record_id} data-variant={r.variant}>
              <th scope="row">
                <span className="variant-name">{r.variant}</span>
                {r.description ? <span className="muted small block">{r.description}</span> : null}
              </th>
              {columns.map((c) => (
                <td key={c.key}><CellValue v={h[c.key]} column={c.label} /></td>
              ))}
            </tr>
          );
        })}
      </tbody>
    </table>
    </div>
  );
}
function Headline({ validation }: { validation: ValidationList }) {
  const baseline = baselineOf(validation.records);
  if (!baseline) {
    return <p className="notice notice-missing">No baseline validation record is available.</p>;
  }
  return (
    <>
      <p className="muted small">
        Baseline: selected ground stop and selected departure rates. Record <code>{baseline.record_id}</code>, results SHA-256{" "}
        <code>{baseline.results_sha256.slice(0, 16)}…</code>
      </p>
      <BaselineHeadline baseline={baseline} />
      <VariantsTable records={validation.records} />
      <p>
        <Link href="/validation">All variants, hourly series and cohort counts in Simulation &amp; Validation</Link>
      </p>
    </>
  );
}

function SourceList({ sources }: { sources: Source[] }) {
  return (
    <ul className="sources">
      {orderSources(sources).map((s) => (
        <li key={s.id} data-source={s.id}>
          <a href={s.url} target="_blank" rel="noopener noreferrer">
            {s.title}
          </a>
          <span className="muted small block">
            {s.publisher}
            {s.published_on ? `, ${s.published_on}` : ""}
          </span>
          <span className="tag">{s.source_type}</span>
        </li>
      ))}
    </ul>
  );
}

function Hero({ data }: { data: OverviewData }) {
  if (data.incident.kind !== "ok" || data.validation.kind !== "ok") return null;
  const baseline = baselineOf(data.validation.data.records);
  if (!baseline) return null;
  const detail = data.baselineDetail?.kind === "ok" ? data.baselineDetail.data : null;
  const hero = heroOf(
    data.incident.data,
    data.claims.kind === "ok" ? data.claims.data : [],
    data.timeline.kind === "ok" ? data.timeline.data : [],
    baseline,
    detail,
  );
  return hero ? <OverviewHero hero={hero} date={data.incident.data.date} /> : null;
}

export function OverviewView({ data }: { data: OverviewData }) {
  return (
    <div className="overview">
      <Hero data={data} />
      <Result result={data.incident} ok={(incident) => <IncidentHeader incident={incident} validation={data.validation} />} />

      <section className="panel" aria-labelledby="headline-title">
        <h2 id="headline-title">Baseline validation: modelled against observed excess</h2>
        <Result result={data.validation} ok={(validation) => <Headline validation={validation} />} />
      </section>

      <div className="columns">
        <section className="panel" aria-labelledby="sources-title">
          <h2 id="sources-title">Key sources</h2>
          <Result result={data.sources} ok={(sources) => <SourceList sources={sources} />} />
        </section>
        <section className="panel" aria-labelledby="timeline-title">
          <h2 id="timeline-title">Key events (UTC)</h2>
          <Result
            result={data.timeline}
            ok={(events) => (
              <Timeline
                events={events}
                claims={data.claims.kind === "ok" ? data.claims.data : []}
                incident={data.incident.kind === "ok" ? data.incident.data : null}
              />
            )}
          />
          <p className="muted small">A time marked &quot;statement&quot; is when a statement was published, not necessarily when the event happened.</p>
        </section>
      </div>

      <section className="panel" aria-labelledby="labels-title">
        <h2 id="labels-title">How numbers are labelled</h2>
        <LabelLegend />
      </section>

      <nav className="panel view-links" aria-label="Other views">
        <h2>Other views</h2>
        <ul>
          <li><Link href="/evidence">Evidence &amp; Timeline</Link>: every claim with its classification and source, and the ground-stop candidates side by side.</li>
          <li><Link href="/network">Dependency Network</Link>: airports, flights and aircraft rotations.</li>
          <li><Link href="/validation">Simulation &amp; Validation</Link>: runs, hourly M and D with the control band, cohort counts and limitations.</li>
        </ul>
      </nav>
    </div>
  );
}
