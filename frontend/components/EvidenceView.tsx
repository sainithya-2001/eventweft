/**
 * Evidence & Timeline (requirement 11.2, design 10.2): the ground-stop candidates side by side, the conflicts between the
 * sources, every claim with its provenance and filters, and the incident timeline in UTC.
 */
import { ClaimsBrowser, type Partners } from "@/components/ClaimsBrowser";
import { Result } from "@/components/Notice";
import { Timeline } from "@/components/Timeline";
import { Wording } from "@/components/Wording";
import {
  BOUNDARIES,
  claimsBehind,
  conflictPartners,
  findConflicts,
  isSelected,
  supportingClaims,
  type Boundary,
  type Conflict,
  type EvidenceData,
} from "@/lib/evidence";
import { formatEastern, formatUtc } from "@/lib/format";
import type { CandidateBoundary, Claim, Incident } from "@/lib/types";

function Time({ iso }: { iso: string }) {
  return (
    <time dateTime={iso} title={formatEastern(iso)}>
      {formatUtc(iso)}
    </time>
  );
}

function BoundaryCell({ b, boundary, sourceId, claims }: { b: CandidateBoundary | null; boundary: Boundary; sourceId: string; claims: Claim[] }) {
  if (!b) return <p className="muted">This source gives no time for this boundary. None is copied from another source.</p>;
  const behind = claimsBehind(sourceId, b, claims);
  const supporting = supportingClaims(sourceId, b, claims, boundary);
  return (
    <dl className="boundary">
      <dt>Wording</dt>
      <dd><Wording text={b.wording} /></dd>
      <dt>Precision</dt>
      <dd><span className="tag" data-field="precision">{b.precision.replace("_", " ")}</span></dd>
      <dt>Model reading</dt>
      <dd><Time iso={b.model_reading_utc} /></dd>
      <dt>Approximation note</dt>
      <dd>{b.note}</dd>
      <dt>Claim</dt>
      <dd>{behind.length ? behind.map((c) => <a key={c.id} href={`#claim-${c.id}`} className="claim-link">{c.id}</a>) : "none"}</dd>
      {supporting.length ? (
        <>
          <dt>Supporting claims, other sources</dt>
          <dd data-field="supporting">
            {supporting.map((c) => (
              <span key={c.id} className="supporting-claim" data-claim={c.id}>
                <a href={`#claim-${c.id}`} className="claim-link">{c.id}</a>{" "}
                <span className="muted small">
                  {(c.sources ?? []).map((s) => s.publisher).join(", ")} gives the same time. {c.uncertainty_note ?? ""}
                </span>
              </span>
            ))}
          </dd>
        </>
      ) : null}
    </dl>
  );
}

function Candidates({ incident, claims }: { incident: Incident; claims: Claim[] }) {
  const sel = incident.ground_stop.selected;
  return (
    <div className="candidates">
      {incident.ground_stop.candidates.map((c) => {
        const selected = isSelected(incident, c.label);
        return (
          <article key={c.label} className={selected ? "candidate candidate-selected" : "candidate"} data-candidate={c.label}>
            <header>
              <h3>{c.label}</h3>
              <p className="muted small">Source <code>{c.source_id}</code></p>
              {selected ? (
                <p className="candidate-status" data-field="status">
                  <span className="badge-selected">selected for the baseline</span> <span className="tag">{sel.classification}</span>
                  <span className="block small">Why: {sel.rationale}</span>
                </p>
              ) : (
                <p className="candidate-status" data-field="status">
                  <span className="tag">not selected for the baseline</span>
                </p>
              )}
            </header>
            {BOUNDARIES.map((boundary) => (
              <section key={boundary} data-boundary={boundary}>
                <h4>{boundary === "start" ? "Ground stop ordered (start)" : "Ground stop lifted (end)"}</h4>
                <BoundaryCell b={c[boundary]} boundary={boundary} sourceId={c.source_id} claims={claims} />
              </section>
            ))}
          </article>
        );
      })}
    </div>
  );
}

function Conflicts({ conflicts }: { conflicts: Conflict[] }) {
  if (conflicts.length === 0) return <p className="muted">The candidates agree on both boundaries.</p>;
  return (
    <>
      {conflicts.map((conflict) => (
        <article className="conflict" key={conflict.boundary} data-conflict={conflict.boundary} role="note">
          <h3>
            <span className="badge-conflict">conflict</span> The sources give different times for the {conflict.boundary === "end" ? "end" : "start"} of the ground stop
          </h3>
          <div className="conflict-sides">
            {conflict.readings.map((r) => (
              <div className="conflict-side" key={r.candidate} data-candidate={r.candidate}>
                <p className="conflict-time"><Time iso={r.boundary.model_reading_utc} /></p>
                <p className="small">{r.candidate}, {r.boundary.precision.replace("_", " ")}: <Wording text={r.boundary.wording} /></p>
                <p className="muted small">{r.boundary.note}</p>
                {r.claims.map((c) => (
                  <div key={c.id} className="conflict-claim">
                    <p><a href={`#claim-${c.id}`} className="claim-link">{c.id}</a> {c.text}</p>
                    {c.uncertainty_note ? <p className="muted small">{c.uncertainty_note}</p> : null}
                  </div>
                ))}
              </div>
            ))}
          </div>
          <p className="muted small">Both readings are kept as candidates. Only the selected candidate sets the baseline ground stop.</p>
        </article>
      ))}
    </>
  );
}

export function EvidenceView({ data }: { data: EvidenceData }) {
  const claims = data.claims.kind === "ok" ? data.claims.data : [];
  const conflicts = data.incident.kind === "ok" ? findConflicts(data.incident.data, claims) : [];
  const partners: Partners = Object.fromEntries(conflictPartners(conflicts));
  const conflicted = new Set(Object.keys(partners));
  return (
    <div className="evidence">
      <h1>Evidence &amp; Timeline</h1>
      <p className="muted">
        Every claim is classified and tied to a source with a short excerpt and a locator. Nothing here is classified <q>confirmed</q>.
      </p>

      <section className="panel" aria-labelledby="candidates-title">
        <h2 id="candidates-title">Ground-stop candidates</h2>
        <Result result={data.incident} ok={(incident) => <Candidates incident={incident} claims={claims} />} />
      </section>

      <section className="panel" aria-labelledby="conflicts-title">
        <h2 id="conflicts-title">Conflicting claims</h2>
        <Result result={data.incident} ok={() => <Conflicts conflicts={conflicts} />} />
      </section>

      <div className="columns columns-wide">
        <section className="panel" aria-labelledby="claims-title">
          <h2 id="claims-title">Claims</h2>
          <Result result={data.claims} ok={(list) => <ClaimsBrowser claims={list} partners={partners} />} />
        </section>
        <section className="panel" aria-labelledby="timeline-title">
          <h2 id="timeline-title">Timeline (UTC)</h2>
          <p className="muted small">Hover a time for the source&apos;s original wording and the Eastern time.</p>
          <Result result={data.timeline} ok={(events) => <Timeline events={events} claims={claims} incident={data.incident.kind === "ok" ? data.incident.data : null} conflicted={conflicted} claimHref={(id) => `#claim-${id}`} />} />
          <p className="muted small">A time marked &quot;statement&quot; is when a statement was published, not necessarily when the event happened.</p>
        </section>
      </div>
    </div>
  );
}
