/** The incident timeline in UTC. The original wording and the Eastern time are in each time's tooltip. */
import { formatEastern, formatUtc } from "@/lib/format";
import type { Claim, TimelineEvent } from "@/lib/types";

export function sortEvents(events: TimelineEvent[]): TimelineEvent[] {
  return [...events].sort((a, b) => (a.time_utc < b.time_utc ? -1 : a.time_utc > b.time_utc ? 1 : a.id.localeCompare(b.id)));
}

export function eventTooltip(e: TimelineEvent): string {
  return `${e.original_time_text} (${e.original_tz}); ${formatEastern(e.time_utc)}`;
}

export function Timeline({ events, claims, conflicted = new Set<string>() }: { events: TimelineEvent[]; claims: Claim[]; conflicted?: Set<string> }) {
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
              <p>{claim ? claim.text : `Claim ${e.claim_id}`}</p>
              <p className="muted small">
                Source wording: {e.original_time_text} · claim {e.claim_id}
                {claim ? (
                  <>
                    {" "}
                    · <span className="tag">{claim.classification}</span> <span className="tag">confidence {claim.confidence}</span>
                  </>
                ) : null}
                {inConflict ? (
                  <>
                    {" "}
                    · <span className="badge-conflict">in conflict</span>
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
