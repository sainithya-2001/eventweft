"use client";

/** Every claim with its classification, confidence, review status, excerpt, locator and source, with two filters. */
import { useMemo, useState } from "react";

import { classificationsOf, filterClaims, sourceTypesOf, type Boundary } from "@/lib/evidence";
import { formatUtc } from "@/lib/format";
import type { Claim } from "@/lib/types";

export type Partners = Record<string, { with: string[]; boundary: Boundary }[]>;

function toggle(set: Set<string>, value: string): Set<string> {
  const next = new Set(set);
  if (next.has(value)) next.delete(value);
  else next.add(value);
  return next;
}

function validTime(value: string | null): string {
  if (!value) return "no time stated (hour-level or undated wording)";
  return /T/.test(value) ? formatUtc(value) : value;
}

function FilterGroup({ legend, values, selected, onToggle }: { legend: string; values: string[]; selected: Set<string>; onToggle: (v: string) => void }) {
  return (
    <fieldset className="filter-group">
      <legend>{legend}</legend>
      {values.map((v) => (
        <label key={v} className="filter-option">
          <input type="checkbox" checked={selected.has(v)} onChange={() => onToggle(v)} />
          {v}
        </label>
      ))}
    </fieldset>
  );
}

function ClaimCard({ claim, partners }: { claim: Claim; partners: Partners[string] | undefined }) {
  return (
    <li className={partners ? "claim claim-conflict" : "claim"} data-claim={claim.id} id={`claim-${claim.id}`}>
      <div className="claim-head">
        <span className="claim-id">{claim.id}</span>
        <span className="tag" data-field="classification">{claim.classification}</span>
        <span className="tag" data-field="confidence">confidence {claim.confidence}</span>
        <span className="tag" data-field="status">review: {claim.status}</span>
        {partners
          ? partners.map((p) => (
              <span className="badge-conflict" key={p.boundary} data-field="conflict">
                conflicts with {p.with.join(", ")} (ground-stop {p.boundary})
              </span>
            ))
          : null}
      </div>
      <p className="claim-text">{claim.text}</p>
      <p className="muted small">Valid time: {validTime(claim.valid_time)}</p>
      {claim.uncertainty_note ? <p className="claim-note">Uncertainty: {claim.uncertainty_note}</p> : null}
      {claim.rationale ? <p className="claim-note">Rationale: {claim.rationale}</p> : null}
      <ul className="claim-sources">
        {(claim.sources ?? []).map((s) => (
          <li key={`${s.source_id}|${s.locator}`} data-source={s.source_id}>
            {s.excerpt ? <blockquote className="excerpt">{s.excerpt}</blockquote> : null}
            {s.dataset_ref ? <p className="small">Dataset: <code>{s.dataset_ref}</code></p> : null}
            <p className="small">
              <a href={s.url} target="_blank" rel="noopener noreferrer">{s.title}</a>
              <span className="muted"> · {s.publisher}</span> <span className="tag">{s.source_type}</span>
            </p>
            <p className="muted small" data-field="locator">Locator: {s.locator}</p>
          </li>
        ))}
      </ul>
    </li>
  );
}

export function ClaimsBrowser({ claims, partners }: { claims: Claim[]; partners: Partners }) {
  const classifications = useMemo(() => classificationsOf(claims), [claims]);
  const sourceTypes = useMemo(() => sourceTypesOf(claims), [claims]);
  const [chosenClassifications, setChosenClassifications] = useState(() => new Set(classifications));
  const [chosenSourceTypes, setChosenSourceTypes] = useState(() => new Set(sourceTypes));
  const shown = filterClaims(claims, chosenClassifications, chosenSourceTypes);
  const everything = shown.length === claims.length;
  return (
    <div className="claims-browser">
      <div className="filters" role="group" aria-label="Filter claims">
        <FilterGroup legend="Classification" values={classifications} selected={chosenClassifications}
          onToggle={(v) => setChosenClassifications((s) => toggle(s, v))} />
        <FilterGroup legend="Source type" values={sourceTypes} selected={chosenSourceTypes}
          onToggle={(v) => setChosenSourceTypes((s) => toggle(s, v))} />
        <p className="muted small" aria-live="polite">{everything ? "Showing every claim." : "Showing the claims that match the filters."}</p>
      </div>
      {shown.length === 0 ? (
        <p className="notice notice-missing">No claims match these filters.</p>
      ) : (
        <ul className="claims">
          {shown.map((c) => (
            <ClaimCard key={c.id} claim={c} partners={partners[c.id]} />
          ))}
        </ul>
      )}
    </div>
  );
}
