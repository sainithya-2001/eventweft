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
| Airport-hour | One airport during one UTC clock hour. |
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
2. THE SYSTEM SHALL create an **aircraft-rotation** dependency from each flight to the next scheduled flight operated by the same tail number on the same day.
3. THE SYSTEM SHALL create an **airport-departure-capacity** dependency from each flight to its origin airport.
4. IF a tail number is missing, or two flights on the same tail overlap in schedule, THEN THE SYSTEM SHALL break the rotation chain at that point, flag the affected flights, and count them in the data-quality report.
5. THE SYSTEM SHALL record, for every dependency, its type, source and target entity, parameters, classification, and evidence references.
6. THE SYSTEM SHALL reject any dependency whose source or target entity does not exist.

## Requirement 5 — Domain-agnostic engine

**User story:** As the platform owner, I want the engine to know nothing about aviation, so that new domains are configurations rather than rewrites.

#### Acceptance criteria
1. THE SYSTEM SHALL implement the engine in terms of generic concepts only: entities, activities, unit resources (one activity at a time, with a minimum gap between uses), rate resources (limited throughput), shocks (resource unavailability windows), and recovery.
2. THE SYSTEM SHALL provide aviation behaviour only through a domain adapter and a configuration file.
3. THE SYSTEM SHALL NOT import any domain module from the engine package; this SHALL be enforced by an automated test.

## Requirement 6 — Simulation runs

**User story:** As an incident researcher, I want to replay the incident with and without the outage, so that I can separate the outage's modelled effect from everything else.

#### Acceptance criteria
1. THE SYSTEM SHALL execute S_outage and S_no_outage from the same initial state, schedule, and parameters, differing only in the ground-stop shock.
2. THE SYSTEM SHALL set the initial state at the ground-stop start: flights that departed before it use their observed departure times; flights after it are simulated.
3. THE SYSTEM SHALL remove observed cancelled and diverted flights from both runs as fixed inputs, and SHALL NOT let an aircraft operate a removed flight.
4. WHEN a flight is removed THEN THE SYSTEM SHALL break the tail's rotation chain and flag the tail's next flight as `position_unknown`, because the model cannot establish where the aircraft is. A `position_unknown` flight SHALL be treated as available at its scheduled departure only under the configured assumption. Flagged flights SHALL be counted in the data-quality report and shown in the network view, and validation SHALL be reported both with and without them.
5. THE SYSTEM SHALL compute each simulated flight's departure as the latest of: its scheduled departure, its aircraft's availability plus the minimum turnaround, and the next departure slot at its origin airport.
6. THE SYSTEM SHALL compute simulated arrival as simulated departure plus scheduled block time, recorded as an `assumed` modelling rule.
7. THE SYSTEM SHALL decompose each simulated delay into `outage_hold`, `capacity_queue`, and `rotation_wait` components that sum to the total delay.
8. THE SYSTEM SHALL resolve simultaneous events in this fixed order: (1) shock ends, (2) arrivals and resource releases, (3) slot requests. Requests at the same instant SHALL be ordered by (ready time, scheduled departure, activity id). A slot that becomes free at the instant a shock ends SHALL go to the highest-priority waiting request.
9. WHEN the same inputs and configuration are run twice THEN THE SYSTEM SHALL produce identical outputs.
10. THE SYSTEM SHALL derive a state for every rate resource in each time step: `operational` (no queue, no shock), `disrupted` (shock active), `recovering` (shock ended, queue not yet cleared), and `restored` (queue cleared after a shock).
11. THE SYSTEM SHALL record the time each airport enters `restored` as its modelled recovery time.
12. THE SYSTEM SHALL never grant more starts from a rate resource than its configured rate allows in any window.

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
10. THE SYSTEM SHALL run the sensitivity variants declared in the configuration before freezing (alternative departure-rate percentiles and every ground-stop timestamp candidate), and SHALL report them alongside the selected baseline. Variants added after freezing SHALL be reported as post-freeze.

## Requirement 8 — Validation

**User story:** As an incident researcher, I want to compare the model's attributed impact with the observed attributed impact, so that I know what the model gets right and what it misses.

#### Acceptance criteria
1. THE SYSTEM SHALL use the configured matched control Wednesdays (default: January 4, January 18, January 25, and February 1, 2023).
2. THE SYSTEM SHALL compute, per airport-hour and in aggregate: M, D, E, R, and percentage error where |D| exceeds the configured minimum.
3. THE SYSTEM SHALL compute D against the control mean, and SHALL also report the minimum and maximum of the control days as a variability band.
4. THE SYSTEM SHALL use departure delay minutes with negative values clipped to zero, for both observed and modelled data.
5. THE SYSTEM SHALL report: excess departure delay minutes (modelled and observed), excess delay minutes per scheduled departure (scheduled departures including cancelled flights, so traffic-volume differences between days do not read as disruption), the hour of peak disruption, recovery time (the first hour after which excess delay stays below the configured threshold for two consecutive hours), and the late-arriving-aircraft contribution.
6. THE SYSTEM SHALL report results for the configured set of reporting airports and for the whole network.
7. THE SYSTEM SHALL record, for every candidate control day, a decision (`retained`, `flagged`, or `excluded`) with a reason and, where relevant, a source. Flagged days stay in the calculation but are marked; excluded days are removed. Both appear in the results.
8. THE SYSTEM SHALL NOT present results as flight-by-flight causal claims.
9. THE SYSTEM SHALL store each validation output as a ValidationRecord linking the outage run, the no-outage run, the control days used, the metric definitions, and the results.

## Requirement 9 — Delay-cause comparison

**User story:** As an incident researcher, I want to use BTS delay categories to check the mechanism, not just the totals.

#### Acceptance criteria
1. THE SYSTEM SHALL compare modelled `rotation_wait` with observed `LateAircraftDelay` excess, and modelled `outage_hold + capacity_queue` with observed `NASDelay` excess, aligned on the arrival side: modelled components are carried to each flight's modelled arrival, counted only for flights whose modelled arrival delay is 15 minutes or more (matching the BTS rule), and aggregated by destination airport and arrival hour; observed cause minutes are aggregated by destination airport and actual arrival hour.
2. THE SYSTEM SHALL report weather, carrier, and security delay minutes separately, labelled `not attributed`.
3. THE SYSTEM SHALL title the comparison "Approximate mechanism comparison — not causal proof" and state why: NAS delay covers more than ground stops, and a late-aircraft code does not show where the original delay began.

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
5. THE SYSTEM SHALL provide a **Simulation and Validation** view showing airport states over time, M, D, E per airport over time, the aggregate metrics, the control-day decisions, and the delay-cause comparison.
6. THE SYSTEM SHALL provide simulation controls to run the ground-stop scenario and the no-ground-stop baseline separately, to load the frozen baseline runs, and to show each run record.
7. THE SYSTEM SHALL load the preloaded investigation without any login.

## Requirement 12 — API

#### Acceptance criteria
1. THE SYSTEM SHALL expose read endpoints for incidents, sources, claims, timeline events, resource states, network (airport level and drill-down), scenarios, runs, and validation results.
2. THE SYSTEM SHALL expose an endpoint to execute a run for an existing scenario, returning a run record.
3. THE SYSTEM SHALL return labels (Requirement 10) with every numeric field in API responses.

## Requirement 13 — Testing

#### Acceptance criteria
1. THE SYSTEM SHALL include property-based tests (Hypothesis) for: identical inputs give identical outputs; no negative delays; delay components sum to total delay; every dependency references existing entities; running a child scenario never alters its parent scenario or run records; every accepted claim has a valid source; every normalized timestamp is timezone-aware UTC; a removed flight never appears in a simulated rotation; no rate resource exceeds its configured rate in any window; re-running from a stored run record reproduces identical outputs; every run record contains the engine version and the full parameter set.
2. THE SYSTEM SHALL include a test that M equals zero for every airport-hour when S_outage and S_no_outage are given the same shock configuration.
3. THE SYSTEM SHALL include the frozen-configuration test (Requirement 7.4) and the engine-isolation test (Requirement 5.3).
4. THE SYSTEM SHALL include a synthetic scenario test (two airports, several aircraft, simultaneous ready times, and a ground stop ending at the same instant as a release) with hand-computed expected departure times, run before any BTS data is used.

## Requirement 14 — Documentation of limits

#### Acceptance criteria
1. THE SYSTEM SHALL document, in the repository and in the interface: BTS covers only reporting carriers' domestic flights; cancellations are fixed inputs, not predictions; arrival times assume no airborne holding; the outage's effects before the ground-stop start are outside the modelled window; and the delay-cause mapping is approximate.
2. THE SYSTEM SHALL show validation failures and misses with the same prominence as successes.
