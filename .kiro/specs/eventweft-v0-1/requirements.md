# Requirements Document — EVENTWEFT v0.1

## Introduction

EVENTWEFT v0.1 is the first end-to-end slice of the platform: **one incident, one real dataset, one complete pipeline.**

The incident is the **January 11, 2023 FAA NOTAM outage and nationwide ground stop**. v0.1 ingests manually curated evidence and Bureau of Transportation Statistics (BTS) on-time flight records. It builds an aviation dependency network, runs a deterministic discrete-event simulation with and without the outage, and validates the model's *excess* impact against the *observed excess* impact relative to matched control days.

**Success criterion:** A judge can open EVENTWEFT, run the 2023 historical replay, inspect the evidence and dependencies, and see where the simulation matches or differs from observed flight operations.

### Glossary

| Term | Meaning |
|---|---|
| Observed | What BTS records for a flight (actual times, delays, cancellations, delay-cause minutes). |
| Modelled | What the simulation engine calculates under the frozen configuration. |
| Attributed | Excess impact associated with the outage by the defined attribution method (M or D below). |
| Not attributed | Impact explained by a recorded BTS category (weather, carrier, security) that the attribution method does not assign to the outage. |
| Residual (R) | R = D − M: observed excess the model does not reproduce. Positive R means the model under-reproduces. R is not automatically "unexplained": it may reflect model limits, missing data, other operational factors, or an unsuitable control baseline. |
| S_outage / S_no_outage | Simulation runs with and without the ground-stop shock, identical otherwise. |
| M | Modelled attribution: S_outage − S_no_outage. |
| A_jan11 / A_control | Observed metric on Jan 11, 2023 / mean observed metric over the matched control Wednesdays. |
| D | Observed attribution: A_jan11 − A_control. |
| E | Signed model error: M − D (equals −R). |
| R | Residual: D − M. |
| Throughput proxy | An airport's departure rate estimated from observed departures on calibration days. It is `inferred`, not measured airport capacity. |
| Airport-hour | One airport during one UTC clock hour; flights are assigned to it by scheduled departure time. |
| Scheduled departures (N) | All scheduled departures from an airport in an airport-hour on a day, including cancelled and diverted flights. The denominator of `excess departure delay minutes per scheduled departure`. |
| Position status | What the model knows about where an aircraft is (`chain_observed_departure`, `chain_simulated`, `schedule_only`, `unknown`, `no_aircraft_identity`). Separate from availability basis. |
| Availability basis | The rule that decides when a unit may start its next activity. An assumed availability never changes the position status. |
| Frozen configuration | The replay configuration file, hashed and recorded before the baseline replay results are inspected. |

---

## Requirement 1 — Incident record

**User story:** As an incident researcher, I want a single structured incident record, so that every claim, dataset, and run is tied to one investigation.

#### Acceptance criteria
1. THE SYSTEM SHALL provide a preloaded incident record for the January 11, 2023 NOTAM outage with an id, name, description, affected scope, and an incident window.
2. THE SYSTEM SHALL store the ground-stop start and end timestamps in UTC, each with a reference to the evidence claim that supports it.
3. WHEN the selected primary sources disagree on a timestamp THEN THE SYSTEM SHALL record every candidate value with its source, its original wording, its precision (`exact_minute`, `approximate`, or `hour_only`), and an approximation note, and SHALL mark the value used by the model as an `assumed` selection with a written rationale.
4. THE SYSTEM SHALL NOT hard-code a ground-stop duration; the duration SHALL be derived from the configured start and end.
5. THE SYSTEM SHALL store timeline events, each with a UTC timestamp, the original timestamp and source time zone as stated, associated entity ids, and a supporting claim id.
6. THE SYSTEM SHALL display timeline events in chronological UTC order, with ties broken by event id.
7. THE SYSTEM SHALL refuse to freeze the configuration while any ground-stop source id, selected value, or rationale is unset.

## Requirement 2 — Evidence and provenance

**User story:** As an incident researcher, I want every claim to carry its source and classification, so that I can verify what the investigation rests on.

#### Acceptance criteria
1. THE SYSTEM SHALL store each source with id, title, publisher, URL, source type (`primary` or `secondary`), and retrieval date.
2. THE SYSTEM SHALL store each claim with text, classification (`confirmed`, `reported`, `inferred`, `assumed`, `hypothetical`), one or more source references, a short supporting excerpt with a locator (page, section, or paragraph) or a dataset reference, valid time where available, associated entity ids, a confidence level (`high`, `medium`, `low`) with an optional uncertainty note, and a review status (`proposed`, `accepted`, `rejected`).
3. IF a claim has no source reference THEN THE SYSTEM SHALL reject it at write time.
4. WHEN a claim's classification is changed to `confirmed` THEN THE SYSTEM SHALL require at least one additional source reference or reviewer rationale, and SHALL record the previous classification in an audit log.
5. THE SYSTEM SHALL NOT change a claim's classification as a side effect of any other operation.
6. THE SYSTEM SHALL store only short excerpts from sources, never full articles.
7. v0.1 SHALL ship with approximately 10 manually curated claims entered through a seed file in the same schema that AI extraction will populate later.

## Requirement 3 — Flight data ingestion

**User story:** As a model builder, I want BTS records normalized consistently, so that the simulation and the validation read the same clean data.

#### Acceptance criteria
1. THE SYSTEM SHALL ingest BTS Reporting Carrier On-Time Performance records for January 11, 2023, the configured control days, and the configured calibration days.
2. THE SYSTEM SHALL convert all scheduled and actual times from airport-local time to UTC using an IANA time-zone lookup for each airport, and SHALL preserve the original local value and its time zone alongside each UTC value.
3. THE SYSTEM SHALL handle the BTS `2400` time value and flights whose actual or scheduled times cross midnight.
4. THE SYSTEM SHALL preserve the BTS delay-cause fields (carrier, weather, NAS, security, late aircraft) unchanged, and SHALL record that BTS populates them only for flights arriving 15 or more minutes late.
5. THE SYSTEM SHALL store normalized data as versioned files and SHALL record a SHA-256 hash of each dataset version.
6. IF a record is missing a field the model requires THEN THE SYSTEM SHALL exclude it from the model input, keep it in the observed dataset, and count it in a data-quality report.

## Requirement 4 — Dependency network

**User story:** As an infrastructure analyst, I want to see how flights, aircraft, and airports depend on each other, so that I can trace how a delay spreads.

#### Acceptance criteria
1. THE SYSTEM SHALL create entities of type airport, flight, and aircraft from the normalized data.
2. THE SYSTEM SHALL create an **aircraft-rotation** dependency from a flight to the next scheduled flight operated by the same tail number on the same day only when the link is valid. A link is valid only if the preceding flight operates in the run and its destination airport equals the succeeding flight's origin airport, with no schedule overlap.
3. THE SYSTEM SHALL create an **airport-departure-capacity** dependency from each flight to its origin airport.
4. IF a tail number is missing, a link is invalid because the predecessor was removed, two flights on the same tail overlap in schedule, or the preceding flight's destination differs from the succeeding flight's origin, THEN THE SYSTEM SHALL break the rotation chain at that point, record a structured reason (`removed_flight`, `schedule_overlap`, `origin_mismatch`, with both airport codes for a mismatch), flag the affected flights, and count them by reason in the data-quality report. THE SYSTEM SHALL NOT infer any aircraft movement between mismatched airports.
5. THE SYSTEM SHALL record, for every dependency, its type, source and target entity, parameters, classification, and evidence references.
6. THE SYSTEM SHALL reject any dependency whose source or target entity does not exist.

## Requirement 5 — Domain-agnostic engine

**User story:** As the platform owner, I want the engine to know nothing about aviation, so that new domains are configurations rather than rewrites.

#### Acceptance criteria
1. THE SYSTEM SHALL implement the engine in terms of generic concepts only: entities, activities, unit resources (one activity at a time, with a minimum gap between uses), rate resources (limited throughput), shocks (resource unavailability windows), and recovery.
2. THE SYSTEM SHALL provide aviation behaviour only through a domain adapter and a configuration file.
3. THE SYSTEM SHALL NOT import any domain module from the engine package; this SHALL be enforced by an automated test.
4. THE SYSTEM SHALL include a synthetic non-aviation test that runs a model built from generic engine concepts only, with the `domains` package made unimportable, and that checks the engine source for aviation terms (design §11). The test SHALL verify hand-computed times, exact delay decomposition, determinism, and input-order independence.

## Requirement 6 — Simulation runs

**User story:** As an incident researcher, I want to replay the incident with and without the outage, so that I can separate the outage's modelled effect from everything else.

#### Acceptance criteria
1. THE SYSTEM SHALL execute S_outage and S_no_outage from the same initial state, schedule, and parameters, differing only in the ground-stop shock.
2. THE SYSTEM SHALL set the initial state at the ground-stop start: flights that departed before it use their observed departure times; flights after it are simulated.
3. THE SYSTEM SHALL remove observed cancelled and diverted flights from both runs as fixed inputs, and SHALL NOT let an aircraft operate a removed flight.
4. WHEN a flight is removed THEN THE SYSTEM SHALL break the tail's rotation chain, SHALL NOT move the aircraft to the removed flight's destination, and SHALL set the tail's next flight to position status `unknown` with the reason `removed_flight`. A chain broken by a schedule overlap or an origin mismatch is treated the same way, with the reason `schedule_overlap` or `origin_mismatch`. Requirements 6.13 and 6.14 govern availability and reporting.
5. THE SYSTEM SHALL compute each simulated flight's departure as the latest of: its scheduled departure, its aircraft's availability plus the minimum turnaround, and the next departure slot at its origin airport.
6. THE SYSTEM SHALL compute simulated arrival as simulated departure plus scheduled block time, recorded as an `assumed` modelling rule. Simulated arrival SHALL NOT be used in any validation metric, and simulated departure delay SHALL NOT be treated as equal to observed arrival delay.
7. THE SYSTEM SHALL decompose each simulated delay into `rotation_wait`, `outage_hold`, and `capacity_queue` over mutually exclusive, consecutive time intervals, and SHALL report delay that accrued before the run start T0 separately as `pre_t0_backlog` (design §5.2c). All values SHALL be integer seconds and at least 0. The three components SHALL sum exactly to the post-T0 delay, and the four parts together SHALL sum exactly to the total delay `simulated start − scheduled start`, with no tolerance. `pre_t0_backlog` is a separate non-disruption diagnostic, SHALL be identical in S_outage and S_no_outage under the same initial conditions, SHALL remain in total departure delay, and SHALL NOT be included in `capacity_queue` or any disruption-component attribution. Time before the activity is ready is `rotation_wait`; time after it is ready and inside a shock window is `outage_hold`; all other waiting time is `capacity_queue`.
8. THE SYSTEM SHALL resolve simultaneous events with a coordinator that does not depend on SimPy tie-breaking, `PriorityResource` ordering, or process creation order. At each instant the phases run in this order: (0) `shock_end`, (1) `shock_start`, (2) `release`, (3) `request`, (4) `grant` (design §5.2a). Requests SHALL be ordered by (ready time, scheduled start, activity id). Event ids `(kind, entity_id, ordinal)` SHALL be unique and deterministic within a run, including repeated events for the same entity. Events SHALL be ordered by the canonical sort key `(time, phase, phase_key, kind, entity_id, ordinal)` in design §5.2a, with ids compared by Unicode code point; the processed order SHALL be recorded in the run result. A shock window is half-open: a grant is allowed at the instant a shock ends and blocked at the instant a shock starts. A slot that is free when a shock ends SHALL go to the lowest-key queued request, including a request that became ready at that same instant.
9. WHEN the same inputs and configuration are run twice, or the same model is given with its activities, units, resources, and shocks in a different order, THEN THE SYSTEM SHALL produce byte-identical outputs.
10. THE SYSTEM SHALL derive a state for every rate resource in each time step: `operational` (no shock active and no shock has ended yet; the queue may be non-empty, which is normal congestion), `disrupted` (shock active), `recovering` (shock ended, queue not yet cleared), and `restored` (queue cleared after a shock). THE SYSTEM SHALL record the queue length with every state sample, and the network view SHALL show the queue length alongside the state.
11. THE SYSTEM SHALL record the time each airport enters `restored` as its modelled recovery time.
12. THE SYSTEM SHALL never grant more starts from a rate resource than its configured rate allows in any window.
13. THE SYSTEM SHALL record for every activity a position status and a separate availability basis (design §5.2b). An assumed availability, such as availability at scheduled departure for a `position_unknown` flight under the configured assumption, SHALL NOT change the position status. An unknown position SHALL NOT be labelled confirmed, observed, or located at any airport in code, API, or interface.
14. THE SYSTEM SHALL count flights with position status `unknown` in the data-quality report, show them in the network view, and report validation with them included and excluded (design §8.1).
15. THE SYSTEM SHALL represent every engine time as an integer number of seconds, treat shock windows as half-open `[start, end)`, and space rate-resource grants by `ceil(3600 / rate)` seconds. A shock that targets a unit resource SHALL be rejected at model validation in v0.1.

## Requirement 7 — Run records and frozen configuration

**User story:** As a reviewer, I want every run to be reproducible and every replay parameter fixed in advance, so that I can trust the validation was not tuned to the answer.

#### Acceptance criteria
1. THE SYSTEM SHALL read every replay parameter from `data/config/aviation_2023_replay.yaml`.
2. THE SYSTEM SHALL derive capacity and turnaround parameters only from the configured calibration days, which SHALL exclude January 10 to 12, 2023 and all control days.
3. WHEN the baseline replay is frozen THEN THE SYSTEM SHALL write a frozen run record containing the configuration hash, dataset hashes, engine version, git commit, execution timestamp, and random seed (null for deterministic runs).
4. IF the configuration hash differs from the frozen record THEN the test suite SHALL fail unless a documented override file exists, giving the reason and the date.
5. THE SYSTEM SHALL store every run record with its scenario id, parameters snapshot, results location, and known limitations.
6. THE SYSTEM SHALL store scenarios with a `parent_id` field and SHALL NOT allow any run to modify an existing scenario or run record.
7. THE SYSTEM SHALL store each model parameter as a ModelParameter record with name, value, unit, classification (`inferred` for calibrated values, `assumed` for rules), and the calibration method or rationale.
8. THE SYSTEM SHALL store each run record with its initial conditions, so that re-running from the record alone reproduces identical outputs.
9. THE SYSTEM SHALL label calibrated departure rates as an `inferred` throughput proxy and SHALL NOT call them airport capacity in code, API, or interface.
10. THE SYSTEM SHALL run the sensitivity variants declared in the configuration before freezing (alternative departure-rate percentiles, a peak variant that uses the largest hourly departure count seen on the calibration days, and every ground-stop timestamp candidate), and SHALL report them alongside the selected baseline. Variants added after freezing SHALL be reported as post-freeze.

## Requirement 8 — Validation

**User story:** As an incident researcher, I want to compare the model's attributed impact with the observed attributed impact, so that I know what the model gets right and what it misses.

#### Acceptance criteria
1. THE SYSTEM SHALL use the configured matched control Wednesdays (default candidates: January 4, January 18, January 25, February 1, February 8, and February 15, 2023).
2. THE SYSTEM SHALL compute, per airport-hour and in aggregate: M, D, E, R, and percentage error where |D| exceeds the configured minimum.
3. THE SYSTEM SHALL compute D against the control mean, and SHALL also report the minimum and maximum of the control days as a variability band.
4. THE SYSTEM SHALL use departure delay minutes with negative values clipped to zero, for both observed and modelled data, assigned to airport-hours by scheduled departure time, and computed over the same set of flights on the observed and modelled sides (design §8.1).
5. THE SYSTEM SHALL make simulated departure delay versus observed departure delay the primary validation comparison, and SHALL report `total excess departure delay minutes` (modelled and observed) and `excess departure delay minutes per scheduled departure` (a system-level delay-burden metric, not the average delay among operated flights), using the exact formulas in design §8.1. The normalized control mean SHALL be the mean of per-day ratios, each control day divided by its own scheduled departure count, and the denominator SHALL be all scheduled departures, including cancelled flights. No eligible-only metric is defined in v0.1. Undefined values (no scheduled departures) SHALL be stored as null and never treated as zero. The report SHALL also include the hour of peak disruption and recovery time (the first hour after which excess delay stays below the configured threshold for two consecutive hours).
5a. THE SYSTEM SHALL report scheduled departures, cancellations, operated departures, diversions, flights missing required data, and eligible flights as separate counts for every airport-hour on the incident day and every control day, and SHALL satisfy `scheduled = cancelled + operated` and `operated = diverted + missing + eligible`. THE SYSTEM SHALL display these counts alongside every raw and normalized validation metric in the interface and API. v0.1 SHALL NOT report an eligible-only (per operated flight) metric unless its definition and interpretation are first documented.
5b. THE SYSTEM SHALL include only eligible flights (operated, not diverted, with required fields and a valid departure delay) in every delay numerator, raw and normalized, observed and modelled. Cancelled flights SHALL NOT be assigned a delay of zero or any other value. Diverted flights SHALL be removed from both runs, SHALL be excluded from the observed and modelled numerators, and SHALL remain in the scheduled-departure denominator. THE SYSTEM SHALL state this treatment in the limitations panel.
6. THE SYSTEM SHALL report results for the configured set of reporting airports and for the whole network.
7. THE SYSTEM SHALL record, for every candidate control day, a decision (`retained`, `flagged`, or `excluded`) with a reason and, where relevant, a source. Flagged days stay in the calculation but are marked; excluded days are removed. Both appear in the results.
8. THE SYSTEM SHALL NOT present results as flight-by-flight causal claims.
9. THE SYSTEM SHALL store each validation output as a ValidationRecord linking the outage run, the no-outage run, the control days used, the metric definitions, and the results.

## Requirement 9 — Delay-cause diagnostic

**User story:** As an incident researcher, I want to see the BTS delay categories next to the model's delay components, without the two being treated as the same measurement.

#### Acceptance criteria
1. THE SYSTEM SHALL show BTS delay-cause minutes as an observed diagnostic, aggregated by destination airport and actual arrival hour, as Jan 11 minus the control mean with the control band, labelled `observed`.
2. THE SYSTEM SHALL report weather, carrier, and security delay minutes separately, labelled `not attributed`.
3. THE SYSTEM SHALL show modelled `pre_t0_backlog`, `rotation_wait`, `outage_hold`, and `capacity_queue` in a separate panel, aggregated by origin airport and scheduled departure hour, labelled `modelled`.
4. THE SYSTEM SHALL NOT compute any difference, ratio, error, or percentage between BTS cause minutes and modelled components, and SHALL NOT treat departure delay and arrival delay as interchangeable. A numerical late-aircraft attribution is deferred until a method is defined and reviewed.
5. THE SYSTEM SHALL title the observed panel "Observed delay-cause diagnostic — not causal proof" and state why: NAS delay covers more than ground stops, BTS populates cause minutes only for flights arriving 15 or more minutes late, and a late-aircraft code does not show where the original delay began.

## Requirement 10 — Labelling in the interface

**User story:** As a judge, I want to always know whether a number is observed, modelled, attributed, or a residual.

#### Acceptance criteria
1. THE SYSTEM SHALL label every number shown in the interface as one of: observed, modelled, attributed (model), attributed (data), not attributed, or residual (not reproduced).
2. THE SYSTEM SHALL visually distinguish observed cancellations, attributed delay estimates, and simulated downstream effects.
3. THE SYSTEM SHALL show a limitations panel on the results view, listing every `assumed` rule and every excluded control day.

## Requirement 11 — Interface views

**User story:** As a judge, I want four views that work without a walkthrough.

#### Acceptance criteria
1. THE SYSTEM SHALL provide an **Incident Overview** view with the incident description, date, key sources, and the key event timeline.
2. THE SYSTEM SHALL provide an **Evidence and Timeline** view listing claims with their classification and source, and plotting the incident timeline in UTC with local-time tooltips.
3. THE SYSTEM SHALL provide a **Dependency Network** view at airport level, with drill-down to an airport's flights and a single tail's rotation chain.
4. WHEN a user selects a dependency THEN THE SYSTEM SHALL show its type, parameters, classification, and evidence.
5. THE SYSTEM SHALL provide a **Simulation and Validation** view showing airport states over time, M, D, E per airport over time, the aggregate metrics with the six cohort counts beside each, the control-day decisions, the observed delay-cause diagnostic, and the modelled delay components.
6. THE SYSTEM SHALL provide controls to re-run each frozen scenario (ground stop and no-ground-stop baseline) from its stored record and verify byte-identical output, to load the frozen baseline runs, and to show each run record.
   - _Note: launching new or modified scenarios is deferred to Butterfly Lab (post-v0.1)._
7. THE SYSTEM SHALL load the preloaded investigation without any login.

## Requirement 12 — API

#### Acceptance criteria
1. THE SYSTEM SHALL expose read endpoints for incidents, sources, claims, timeline events, resource states, network (airport level and drill-down), scenarios, runs, and validation results.
2. THE SYSTEM SHALL expose an endpoint to execute a run for an existing scenario, returning a run record.
3. THE SYSTEM SHALL return labels (Requirement 10) with every numeric field in API responses.

## Requirement 13 — Testing

#### Acceptance criteria
1. THE SYSTEM SHALL include property-based tests (Hypothesis) for: identical inputs give identical outputs; no negative delays; every dependency references existing entities; running a child scenario never alters its parent scenario or run records; every accepted claim has a valid source; every normalized timestamp is timezone-aware UTC; a removed flight never appears in a simulated rotation; no rate resource exceeds its configured rate in any window; re-running from a stored run record reproduces identical outputs; every run record contains the engine version and the full parameter set; delay components and `pre_t0_backlog` are non-negative integers that sum exactly to the total and tile `[scheduled start, simulated start)` without overlap; every rotation link and chain status has predecessor destination equal to successor origin; cohort counts satisfy the identities in Requirement 8.5a; event order is independent of input order and ties are broken by stable keys; shuffling the order of model inputs gives byte-identical outputs.
2. THE SYSTEM SHALL include a test that M equals zero for every airport-hour when S_outage and S_no_outage are given the same shock configuration.
3. THE SYSTEM SHALL include the frozen-configuration test (Requirement 7.4) and the engine-isolation test (Requirement 5.3).
4. THE SYSTEM SHALL include a synthetic scenario test (two airports, several aircraft, simultaneous ready times, and a ground stop ending at the same instant as a release) with hand-computed expected departure times, run before any BTS data is used.
5. THE SYSTEM SHALL include the synthetic non-aviation engine test (Requirement 5.4).
6. THE SYSTEM SHALL register the Hypothesis profiles `fast` and `full` in one place, select the profile only through `HYPOTHESIS_PROFILE`, fail on an unknown profile name, and print the active profile in the test header. Test selection for hooks SHALL use pytest markers, and an automated check SHALL fail if any hook filter selects zero tests (design §11.1).
7. THE SYSTEM SHALL include unit tests for valid and invalid aircraft location continuity, cohort counting and numerator eligibility, event tie-breaking, and pre-T0 backlog separation (design §11).

## Requirement 14 — Documentation of limits

#### Acceptance criteria
1. THE SYSTEM SHALL document, in the repository and in the interface: BTS covers only reporting carriers' domestic flights; cancellations are fixed inputs, not predictions; arrival times assume no airborne holding; the outage's effects before the ground-stop start are outside the modelled window; BTS cause codes are an observed arrival-side diagnostic with no numerical link to modelled departure-delay components; and diverted flights are removed from both runs.
2. THE SYSTEM SHALL show validation failures and misses with the same prominence as successes.
