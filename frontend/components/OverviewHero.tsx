/**
 * The Overview hero: a plain-language headline, the "woven strands" figure, and three findings. Every number is a
 * labelled value with its chip; every time is a <time> element. The wording says "reproduced" and "attributed", never
 * "caused" (evidence-integrity steering). All values come from the API or snapshot responses (lib/hero.ts).
 */
import Link from "next/link";

import { CellValue, ColumnHeader, LabelChip, Labelled, LabelledText } from "@/components/Labelled";
import { WovenStrands } from "@/components/WovenStrands";
import { formatEastern, formatUtc, formatUtcTime } from "@/lib/format";
import { numberWord, type Hero, type HeroFigure } from "@/lib/hero";
import { columnLabelOf, LABELS } from "@/lib/labels";

/** "January 11, 2023": the incident date as written in the headline (no weekday). */
function headlineDate(day: string): string {
  return new Date(`${day}T12:00:00Z`).toLocaleDateString("en-US", { month: "long", day: "numeric", year: "numeric", timeZone: "UTC" });
}

function Time({ iso, eastern = false }: { iso: string; eastern?: boolean }) {
  return (
    <time dateTime={iso} title={formatEastern(iso)}>
      {eastern ? formatEastern(iso) : formatUtcTime(iso)}
    </time>
  );
}

function figureLabel(figure: HeroFigure): string {
  const peakD = figure.hours.reduce((a, b) => ((b.D.value ?? -Infinity) > (a.D.value ?? -Infinity) ? b : a));
  return (
    `The day on one UTC axis from ${formatUtc(new Date(figure.t0).toISOString())} to ${formatUtc(new Date(figure.t1).toISOString())}, in four lanes: ` +
    `${figure.events.length} timeline claims as dots, hourly D (attributed, data), hourly M (attributed, model) and hourly R (residual) as bars. ` +
    `The selected ground stop, ${formatUtcTime(figure.band.start)} to ${formatUtcTime(figure.band.end)}, is shaded, and dashed lines join the claims that state an order or lift time ` +
    `(${figure.stitches.map((s) => formatUtcTime(s.time)).join(", ")}) to the data. D peaks in the hour from ${formatUtcTime(peakD.hour)}. ` +
    `Hours before the summary window opens at ${formatUtcTime(figure.windowStart)} are hatched: they are outside the model. ` +
    "Every value is in the tables below the figure."
  );
}

function FigureTables({ figure }: { figure: HeroFigure }) {
  const cols = [
    { key: "D" as const, text: "D, flight data" },
    { key: "M" as const, text: "M, model" },
    { key: "R" as const, text: "R, error" },
  ];
  const labels = cols.map((c) => columnLabelOf(figure.hours.map((h) => h[c.key])));
  const unit = figure.hours[0]?.D.unit;
  return (
    <details className="text-alternative">
      <summary>The figure as tables</summary>
      <div className="table-scroll">
        <table className="strands-events">
          <caption>Evidence lane: one row per timeline claim (UTC).</caption>
          <thead>
            <tr><th scope="col">Time (UTC)</th><th scope="col">Claim</th><th scope="col">Event</th></tr>
          </thead>
          <tbody>
            {[...figure.events, ...figure.outside].map((e) => (
              <tr key={e.id} data-strands-event={e.claimId}>
                <th scope="row"><time dateTime={e.time}>{formatUtc(e.time)}</time></th>
                <td><a href={e.href}>{e.claimId}</a></td>
                <td><span className="event-title">{e.title}</span>{figure.outside.includes(e) ? " (outside the axis)" : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="table-scroll">
        <table className="strands-hours">
          <caption>Flight data, model and error lanes: total excess departure delay minutes by UTC hour.</caption>
          <thead>
            <tr>
              <th scope="col">Hour (UTC)</th>
              {cols.map((c, i) => (
                <th scope="col" key={c.key}><ColumnHeader label={labels[i]} unit={unit}>{c.text}</ColumnHeader></th>
              ))}
            </tr>
          </thead>
          <tbody>
            {figure.hours.map((h) => (
              <tr key={h.hour} data-hour={h.hour}>
                <th scope="row"><time dateTime={h.hour}>{formatUtc(h.hour)}</time></th>
                {cols.map((c, i) => (
                  <td key={c.key}><CellValue v={h[c.key]} column={labels[i]} /></td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

export function OverviewHero({ hero, date }: { hero: Hero; date: string }) {
  const f = hero.figure;
  return (
    <section className="panel hero" aria-labelledby="hero-title" data-testid="hero">
      <h1 id="hero-title" className="hero-title">
        <time dateTime={date}>{headlineDate(date)}</time>: the FAA stopped every domestic departure.
      </h1>
      <p className="hero-sub">
        For <LabelledText label="modelled">{hero.duration.text}</LabelledText>, from <Time iso={hero.start} /> (<Time iso={hero.start} eastern />) to{" "}
        <Time iso={hero.end} /> (<Time iso={hero.end} eastern />): the selected, assumed reading of the sources.
      </p>
      <p className="hero-pitch">
        EVENTWEFT stitches four kinds of evidence into one reconstruction of the day, and shows exactly where its model is right and wrong.
      </p>

      {f ? (
        <figure className="strands-figure">
          <WovenStrands figure={f} label={figureLabel(f)} />
          <figcaption className="small">
            <ul className="chart-legend strands-legend">
              <li><span className="strands-key strands-key-dot" /> Evidence: a timeline claim (opens it on the Evidence page)</li>
              <li><span className="legend-line" style={{ background: LABELS.attributed_data.colour }} data-key="D" /> Flight data: hourly D <LabelChip label="attributed_data" /></li>
              <li><span className="legend-line" style={{ background: LABELS.attributed_model.colour }} data-key="M" /> Model: hourly M <LabelChip label="attributed_model" /></li>
              <li><span className="strands-key strands-key-bar" style={{ background: LABELS.residual.colour }} data-key="R" /> Error: hourly R, the part not reproduced <LabelChip label="residual" /></li>
              <li data-legend="before-window"><span className="legend-hatch" /> Before the summary window (<time dateTime={f.windowStart}>{formatUtcTime(f.windowStart)}</time>): outside the model</li>
              <li><span className="legend-band strands-key-band" /> Selected ground stop; dashed lines: claims that state an order or lift time</li>
            </ul>
            {f.conflict ? (
              <p className="strands-conflict" data-conflict={f.conflict.boundary} role="note">
                The sources disagree on the {f.conflict.boundary}: {f.conflict.times.map((t, i) => (
                  <span key={t}>{i ? " vs " : ""}<time dateTime={t}>{formatUtcTime(t)}</time></span>
                ))}{" "}
                ({f.conflict.claimIds.map((id, i) => (
                  <span key={id}>{i ? ", " : ""}<a href={`/evidence#claim-${id}`}>{id}</a></span>
                ))}). The model uses <time dateTime={hero.end}>{formatUtcTime(hero.end)}</time>.
              </p>
            ) : null}
            {f.outside.length ? (
              <p className="muted">
                Outside the axis:{" "}
                {f.outside.map((e, i) => (
                  <span key={e.id}>{i ? "; " : ""}<a href={e.href}>{e.claimId}</a> <span className="event-title">{e.title}</span> (<time dateTime={e.time}>{formatUtc(e.time)}</time>)</span>
                ))}
                .
              </p>
            ) : null}
          </figcaption>
          <FigureTables figure={f} />
        </figure>
      ) : null}

      <ul className="hero-cards">
        <li className="hero-card" data-card="share">
          <p className="hero-card-value"><Labelled v={hero.share} hideUnit /></p>
          <p>of the extra delay reproduced by the model</p>
        </li>
        <li className="hero-card" data-card="D">
          <p className="hero-card-value"><Labelled v={hero.D} /></p>
          <p>
            extra delay compared with {numberWord(hero.controlDays.count)} normal {hero.controlDays.allWednesdays ? "Wednesdays" : "control days"}
          </p>
        </li>
        {hero.gap ? (
          <li className="hero-card" data-card="gap">
            <p className="hero-card-value"><Labelled v={hero.gap} /></p>
            <p>
              between the <Link href="/evidence#candidates-title">two official end times</Link>, both run as model inputs
            </p>
          </li>
        ) : null}
      </ul>

      <p className="hero-audience">For incident investigators, aviation analysts and journalists who need every number traced to a source.</p>
      <p className="hero-links">
        <Link href="/network?airport=ATL#details">Follow one flight through the day</Link>
        <Link href="/validation#what-if">What if the response had been different?</Link>
        <Link href="/evidence">See every source</Link>
      </p>
    </section>
  );
}
