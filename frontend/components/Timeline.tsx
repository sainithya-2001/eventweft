/**
 * The incident timeline in UTC. Each event shows a short title, its time, the claim's classification and confidence,
 * and a link to the claim; the original wording and the Eastern time are in the time's tooltip.
 *
 * When the claim behind an event comes from a ground-stop candidate's source and is dated on the incident day, the title
 * carries that candidate's tag, such as "(S1)".
 */
import { formatEastern, formatUtc } from "@/lib/format";
import type { Claim, Incident, TimelineEvent } from "@/lib/types";

export function sortEvents(events: TimelineEvent[]): TimelineEvent[] {
  return [...events].sort((a, b) => (a.time_utc < b.time_utc ? -1 : a.time_utc > b.time_utc ? 1 : a.id.localeCompare(b.id)));
}

export function eventTooltip(e: TimelineEvent): string {
  return `${e.original_time_text} (${e.original_tz}); ${formatEastern(e.time_utc)}`;
}

/** "S1" when the claim's source is candidate S1's source and the claim is dated on the incident day. */
export function candidateTag(claim: Claim | undefined, incident: Incident | null): string | null {
  if (!claim || !incident || !claim.valid_time?.startsWith(incident.date)) return null;
  const ids = new Set((claim.sources ?? []).map((s) => s.source_id));
  const found = incident.ground_stop.candidates.find((c) => ids.has(c.source_id));
  return found ? (found.label.split(" ")[0] ?? found.label) : null;
}

export function eventTitle(e: TimelineEvent, claim: Claim | undefined, incident: Incident | null): string {
  const base = e.title ?? claim?.text ?? `Claim ${e.claim_id}`;
  const tag = candidateTag(claim, incident);
  return tag ? `${base} (${tag})` : base;
}

interface TimelineProps {
  events: TimelineEvent[];
  claims: Claim[];
  incident?: Incident | null;
  conflicted?: Set<string>;
  /** Where a claim link points: an anchor on the evidence view by default. */
  claimHref?: (claimId: string) => string;
}

export function Timeline({ events, claims, incident = null, conflicted = new Set<string>(), claimHref = (id) => `/evidence#claim-${id}` }: TimelineProps) {
  const byId = new Map(claims.map((c) => [c.id, c]));
  return (
    <ol className="timeline">
      {sortEvents(events).map((e) => {
        const claim = byId.get(e.claim_id);
        const inConflict = conflicted.has(e.claim_id);
        return (
          <li key={e.id} data-event={e.id} data-conflict={inConflict ? "true" : undefined}>
            <time dateTime={e.time_utc} title={eventTooltip(e)}>
              {formatUtc(e.time_utc)}
            </time>
            <div>
              <p className="event-title">{eventTitle(e, claim, incident)}</p>
              <p className="muted small">
                <a href={claimHref(e.claim_id)} className="claim-link" title={claim?.text}>
                  {e.claim_id}
                </a>
                {claim ? (
                  <>
                    <span className="tag">{claim.classification}</span> <span className="tag">confidence {claim.confidence}</span>
                  </>
                ) : null}
                {inConflict ? (
                  <>
                    {" "}
                    <span className="badge-conflict">in conflict</span>
                  </>
                ) : null}
              </p>
            </div>
          </li>
        );
      })}
    </ol>
  );
}
