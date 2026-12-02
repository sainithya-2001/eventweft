# Design Document — EVENTWEFT v0.1

## 1. Overview

v0.1 is a thin vertical slice through every layer of EVENTWEFT:

```
BTS files + curated evidence
        │
        ▼
 ingest (normalize, UTC, hash) ──► data/normalized/*.parquet + manifest.json
        │
        ▼
 aviation adapter ──► generic entities, activities, resources, shocks
        │
        ▼
 engine (SimPy, deterministic) ──► S_outage, S_no_outage results + run records
        │
        ▼
 validation (M, D, E per airport-hour) ──► results/*.parquet
        │
        ▼
 FastAPI ──► Next.js (Incident Overview · Evidence & Timeline · Dependency Network · Simulation & Validation)
```

The engine is domain-agnostic. Everything aviation-specific lives in `domains/aviation/` and `data/config/aviation_2023_replay.yaml`.

## 2. Repository structure

```
eventweft/
├── .kiro/                      # specs, steering, hooks (never gitignored)
├── backend/
│   ├── eventweft/
│   │   ├── engine/             # generic: activities, resources, shocks, simulate()
│   │   ├── domains/aviation/   # adapter.py, calibrate.py
│   │   ├── ingest/             # bts.py, timezones.py, quality.py
│   │   ├── evidence/           # models.py, service.py (classification rules)
│   │   ├── runs/               # records.py, freeze.py, scenarios.py
│   │   ├── validation/         # metrics.py, causes.py
│   │   ├── config.py           # loads + validates the replay YAML (pydantic)
│   │   └── api/                # FastAPI app and routes
│   └── tests/
│       ├── unit/
│       ├── properties/         # Hypothesis
│       └── integration/
├── frontend/                   # Next.js + React + TypeScript + React Flow
├── data/
│   ├── raw/                    # BTS downloads (gitignored; see docs/data.md)
│   ├── normalized/             # committed Parquet for the 9 days used + manifest.json
│   ├── seed/evidence.yaml      # ~10 curated sources and claims
│   ├── config/aviation_2023_replay.yaml
│   └── frozen/baseline_2023.json
├── results/                    # run outputs (Parquet) + run records (JSON)
└── docs/                       # data.md, methodology.md, limitations.md
```

The normalized Parquet for the 11 required days is committed so judges can run the app without downloading BTS data. Raw downloads stay out of git, with download steps in `docs/data.md`.

## 3. Data model

SQLAlchemy models; PostgreSQL in docker-compose, SQLite allowed for tests. Flight-level data stays in Parquet; the database holds investigation objects.

| Object | Key fields |
|---|---|
| Incident | id, name, description, scope, window_start_utc, window_end_utc |
| Source | id, title, publisher, url, source_type (primary/secondary), published_on, retrieved_on |
| Claim | id, incident_id, text, classification, status, valid_time, entity_ids, confidence (high/medium/low), uncertainty_note, rationale |
| ClaimSource | claim_id, source_id, excerpt (short) or dataset_ref, locator |
| TimelineEvent | id, incident_id, time_utc, original_time_text, original_tz, entity_ids, claim_id |
| ModelParameter | id, name, value, unit, classification (inferred/assumed), method_or_rationale, config_sha256 |
| ClaimAudit | claim_id, from_classification, to_classification, reason, changed_at |
| Entity | id, type, attrs (JSON) — airport/flight/aircraft (from adapter) |
| Dependency | id, type, source_id, target_id, params (JSON), classification, evidence_claim_ids |
| Scenario | id, parent_id (nullable), name, shock_overrides (JSON), created_at — immutable |
| RunRecord | id, scenario_id, config_sha256, dataset_sha256s, engine_version, git_commit, seed, started_at, initial_conditions_path, parameters (JSON), results_path, limitations (JSON) — immutable |
| ValidationRecord | id, outage_run_id, no_outage_run_id, control_day_decisions (JSON), metric_definitions (JSON), results_path, created_at — immutable |

Classification values: `confirmed`, `reported`, `inferred`, `assumed`, `hypothetical`.
Claim status values: `proposed`, `accepted`, `rejected`.

Rules enforced in `evidence/service.py`:
- A claim with no ClaimSource row is rejected.
- `set_classification(claim, "confirmed", reason, extra_source_id=None)` requires an extra source or a reviewer rationale, and writes a ClaimAudit row.
- No other function may write `Claim.classification`. Direct assignment, a constructor argument, and bulk `UPDATE` statements on claims raise.
- A claim never starts as `confirmed`. An `assumed` claim needs a rationale. Duplicate source, claim, and timeline event ids are rejected.
- An excerpt is at most 300 characters and always comes with a locator (or a dataset reference). `ClaimAudit` rows are append-only.
- Timeline events are listed in UTC order, ties broken by event id in code point order, and keep the original time text and zone as stated.

## 4. Ingestion

`ingest/bts.py` reads the BTS Reporting Carrier On-Time Performance files and keeps:
`FlightDate, Reporting_Airline, Tail_Number, Flight_Number_Reporting_Airline, Origin, Dest, CRSDepTime, DepTime, DepDelayMinutes, CRSArrTime, ArrTime, ArrDelayMinutes, CRSElapsedTime, Cancelled, CancellationCode, Diverted, CarrierDelay, WeatherDelay, NASDelay, SecurityDelay, LateAircraftDelay`.

Time handling (`ingest/timezones.py`):
- Airport → IANA time zone via the `airportsdata` package (IATA key); missing airports go in the data-quality report.
- `hhmm` local times are combined with `FlightDate`; `2400` becomes 00:00 the next day.
- Scheduled arrival = scheduled departure (UTC) + `CRSElapsedTime`, which avoids midnight ambiguity in `CRSArrTime`.
- Actual departure on the next day is detected when `DepTime` is much earlier than `CRSDepTime` and `DepDelayMinutes` is large; the rule and its count go in the quality report.
- Every stored timestamp is timezone-aware UTC. The original `hhmm` value and the airport's IANA zone are kept in `*_local_raw` and `tz` columns.
- Evidence timestamps (e.g. FAA times in ET) keep the original text and zone in TimelineEvent; `America/New_York` handles EST vs EDT.

Output: one Parquet file per day plus `manifest.json` with each file's SHA-256 and row count. Rows the adapter would reject go to a separate `<day>.excluded.parquet` with their reasons, and the data-quality report counts them by reason and counts those that carry a tail number (`excluded_rows_with_tail`), which the adapter treats as chain breaks (§6).

## 5. Generic engine (`engine/`)

### 5.1 Concepts

| Concept | Meaning | Aviation mapping (adapter only) |
|---|---|---|
| Activity | Work with scheduled start, duration, required resources | Flight (start = scheduled departure, duration = scheduled block time) |
| UnitResource | Used by one activity at a time, with a minimum gap between uses | Aircraft (tail), gap = minimum turnaround |
| RateResource | Grants starts at a limited rate | Airport departures, rate = departures per hour |
| Shock | A RateResource is unavailable in a time window (v0.1; unit-resource shocks are rejected, §5.2a) | Ground stop: all airport departure resources unavailable |
| FixedOutcome | Activity whose outcome is given, not simulated | Flights departed before T0; cancelled or diverted flights (removed) |

The engine package never imports `domains/`. A test parses every module under `engine/` and fails on any `domains` import. A second test runs a non-aviation model through the engine with `domains` blocked (§11).

### 5.2 Time model and activity rules

Time model:
- Every engine time is an integer number of seconds on the UTC axis. Floats are never used for times, so ties are exact and sums are exact.
- A shock window is half-open, `[start, end)`, with `start < end`. A resource is blocked at instant `t` when some window of that resource has `start ≤ t < end`. Overlapping or touching windows on one resource act as their union.
- A rate resource has an integer rate `r` per hour (1 to 3600). Its grant spacing is `s = ceil(3600 / r)` seconds. Rounding up can only lower the effective rate, so the cap in Requirement 6.12 always holds.
- Activity durations are at least 1 second and unit gaps are at least 0, so an activity never ends at the instant it starts.
- Ids are strings, compared by Unicode code point. Ids are unique within each kind (activities, unit resources, rate resources, shocks); the adapter emits fixed-width ids and the engine rejects duplicates within a kind.

Per-activity quantities (`T0` = run start, the ground-stop start):

| Quantity | Definition |
|---|---|
| `scheduled_start` | Input. |
| `unit_ready` | `pred.sim_end + unit.min_gap` when the activity has a chain predecessor; otherwise `scheduled_start` (an assumption, see §5.2b). |
| `ready` | `max(scheduled_start, unit_ready)`. |
| `sim_start` | The instant the activity's request is granted (§5.2a). |
| `sim_end` | `sim_start + duration`. |

A `FixedOutcome(departed)` activity has `sim_start = observed_start`, never makes a request, and ends at `observed_start + duration`. A `FixedOutcome(removed)` activity does not exist in the run (§5.2b). Each rate resource starts the run idle with `next_free = T0`; this is an assumed initial condition, identical in both runs, and appears in the limitations. An activity that is not fixed and has `ready < T0` enters the queue at `T0` but keeps its true `ready` as its priority key.

In the aviation adapter, a flight with an observed departure before T0 is `FixedOutcome(departed)`; its end is observed departure + scheduled block time (no observed arrival after T0 is used).

Determinism: no randomness in v0.1; the seed is recorded as `null`. Every iteration uses an explicit sort key. Model inputs are sorted into canonical order before the run, and results are serialized sorted by activity id, so shuffling the input lists gives byte-identical output.

### 5.2a Event scheduling in SimPy

`simpy.PriorityResource` orders only the waiting requests of one resource, and equal keys fall back to insertion order. It cannot order shock boundaries, releases, and requests across resources at the same instant. The engine therefore does not use `Resource` or `PriorityResource` to decide order.

SimPy supplies the clock. One coordinator process per run owns all state changes. It keeps a min-heap of distinct instants that have pending work (shock boundaries, activity completions, unit-ready times, rate-resource wake-ups). At each instant it runs the phases below in order, and within a phase it processes items in the `phase_key` shown. No outcome depends on SimPy's own tie-breaking or on process creation order.

| Phase | Name | Action | `phase_key` |
|---|---|---|---|
| 0 | `shock_end` | Windows with `end == t` stop applying. | (resource_id, shock_id) |
| 1 | `shock_start` | Windows with `start == t` begin to apply. | (resource_id, shock_id) |
| 2 | `release` | Activities with `sim_end == t` complete. Each successor's `unit_ready` becomes `t + min_gap`, and its request is scheduled for `max(scheduled_start, unit_ready)`. Rate resources whose `next_free == t` become free. | completions first, by (activity_id); then resource releases, by (resource_id) |
| 3 | `request` | Activities with `ready == t` join their rate resource's queue. | (ready, scheduled_start, activity_id) |
| 4 | `grant` | For each rate resource in resource_id order: if it is not blocked at `t`, `t ≥ next_free`, and its queue is non-empty, grant the lowest-key queued request, set `sim_start = t`, and set `next_free = t + s`. | (resource_id, ready, scheduled_start, activity_id) |

Stable tie-breaking. Every event has an id `(kind, entity_id, ordinal)`. The ordinal is the number of earlier events with the same `kind` and `entity_id` in the run, counted from 0 in processing order, so repeated events for one entity (for example a rate resource's releases) get distinct, deterministic ids; `kind` separates kinds that share an entity id, and entity ids are unique per kind. Event ids are therefore unique within a run. The canonical sort key is the fixed-shape tuple `(time: int, phase: int, phase_key, kind: str, entity_id: str, ordinal: int)`. The `phase_key` always has the same element types within a phase (integers first, then strings), so tuple comparison never mixes types. `event_trace` writes each event as a JSON array in exactly this field order, with integers as integers and strings unchanged, and no other representation is allowed. Events with the same time and phase are ordered by `phase_key`, and events that also share it by `kind`, `entity_id`, and `ordinal`. The heap never compares objects, so no ordering falls back to insertion order, hash order, object identity, or SimPy's internal event id. Strings compare by Unicode code point, and integers compare numerically. The coordinator records every processed event in `RunResult.event_trace`, so tests can assert the exact order and its independence from input order.

Consequences, each pinned by a test:
- At most one grant per rate resource per instant.
- A shock that ends at `t` allows a grant at `t`. A shock that starts at `t` blocks a grant at `t`.
- A request that becomes ready at `t` is queued before any grant at `t`. It does not jump ahead of earlier-ready requests, and it is not excluded from the grant at `t`.
- A completion at `t` with `min_gap = 0` makes the successor ready at `t`, and it competes in the same instant's grant phase.
- Grants are instantaneous. No "slot in progress" exists when a shock starts, so a shock blocks every later grant from `start`. This replaces the earlier assumption that a departure in progress finishes its hold.
- No burst credit accumulates during a shock. After a shock ends the queue drains at one grant per `s` seconds, starting at `max(end, next_free)`.
- A resource with a non-empty queue that cannot grant at `t` sets a wake-up at the later of `next_free` and the end of the merged shock span covering `t`.
- A shock that targets a unit resource is not supported in v0.1 and is rejected at model validation.

Worked vector, in minutes after T0 for readability (the engine uses seconds). One rate resource with rate 6 per hour (`s` = 10 min), a shock `[00:00, 00:30)`, four activities on four different units with duration 60, scheduled starts a1 = 10, a2 = 10, a3 = 20, a4 = 30:

| Activity | S_outage `sim_start` | S_outage `outage_hold` | S_outage `capacity_queue` | S_no_outage `sim_start` | S_no_outage `capacity_queue` |
|---|---|---|---|---|---|
| a1 | 30 | 20 | 0 | 10 | 0 |
| a2 | 40 | 20 | 10 | 20 | 10 |
| a3 | 50 | 10 | 20 | 30 | 10 |
| a4 | 60 | 0 | 30 | 40 | 10 |

At `t = 30` the shock ends (phase 0), a4's request is queued (phase 3), and the grant (phase 4) goes to a1 because its key is lowest. a4 is queued in the same instant but is served last because its key is highest, not because of arrival order. This vector is committed in the synthetic tests with its own hand computation, not generated by the engine.

Decisions made in task 3 (`engine/`):
- Grant `phase_key` is `(resource_id, ready, scheduled_start, activity_id)`. Resources grant in `resource_id` order, so the resource id comes first. The queue itself is still ordered by `(ready, scheduled_start, activity_id)`. A resource grants at most once per instant, so the key is unique.
- Event kinds and entity ids: `shock_end` and `shock_start` use the shock id, `activity_end` and `request` use the activity id, `resource_release` and `grant` use the rate resource id. Phase 2 keys are `(0, activity_id)` for completions and `(1, resource_id)` for releases. Shock events use `(resource_id, shock_id)`. Request events use `(ready, scheduled_start, activity_id)`.
- Removal takes precedence over a declared break. When the previous activity on a unit was removed, the next activity is `after_removed`, even if the adapter also supplied break reasons. This matches Requirement 6.4 and the rule that a mismatch after a removed flight reports only `removed_flight`.
- A unit resource and a rate resource may share an id, because ids are unique per kind. A shock whose `resource_id` names a rate resource targets that rate resource, even when a unit has the same id. A shock is rejected as a unit-resource shock only when the id names no rate resource and names a unit resource.
### 5.2b Removed activities, aircraft position, and availability

Two separate facts are kept apart:
- **Chain status** (in the aviation adapter, **position status**): what the model knows about where the unit is.
- **Availability basis**: the rule used to decide when the unit can start the next activity.

An availability assumption never upgrades a position status. A unit whose position is unknown stays `unknown` even though the model lets it start at its scheduled time.

Generic engine fields per activity, and the aviation adapter's names for them:

| Engine `chain_status` | Meaning | Aviation `position_status` | Flagged `position_unknown` |
|---|---|---|---|
| `from_fixed` | Predecessor is `FixedOutcome(departed)` | `chain_observed_departure` (predecessor's departure is observed; its arrival is modelled by the arrival rule, not observed) | no |
| `from_simulated` | Predecessor was simulated in this run | `chain_simulated` | no |
| `chain_start` | First activity of the unit in the run, with no break declared; the schedule is the only evidence | `schedule_only` | no |
| `after_removed` | Previous activity on the unit was removed | `unknown` (reason `removed_flight`) | yes |
| `broken` | The adapter declared a break and supplied a structured reason (§6), whether or not an earlier activity exists on the unit | `unknown` (reasons `schedule_overlap`, `origin_mismatch`; may list both; or `excluded_row` alone) | yes |
| `no_unit` | Activity has no unit (missing tail number) | `no_aircraft_identity` | no |

| Engine `availability_basis` | Rule | Used with |
|---|---|---|
| `predecessor_end_plus_gap` | `unit_ready = pred.sim_end + min_gap` | `from_fixed`, `from_simulated` |
| `assumed_at_scheduled_start` | `unit_ready = scheduled_start`, named in the config (`position_unknown_assumption` for `after_removed` and `broken`; a schedule assumption for `chain_start`) | `chain_start`, `after_removed`, `broken` |
| `unconstrained` | No unit wait | `no_unit` |

Rules:
- The model never moves a unit across a removed activity, and never infers movement between mismatched airports. After a removed flight it does not place the aircraft at the removed flight's destination. A `chain_*` status exists only when the predecessor's destination equals the successor's origin (§6).
- `position_airport` is set only for `chain_observed_departure` and `chain_simulated`; it is null otherwise.
- The word `confirmed` is reserved for evidence claims. Position statuses are model states and are never labelled confirmed, observed, or "available at <airport>" when the status is `unknown`, `schedule_only`, or `no_aircraft_identity`. The interface shows "position unknown, availability assumed".
- Flights with status `unknown` are counted in the data-quality report and shown in the network view. Validation is reported with them included and with them excluded. "Excluded" removes them from the metric numerators of M, D, E, R only; they are still simulated and their denominators are unchanged. `schedule_only` and `no_aircraft_identity` are counted but not flagged or excluded.

Resource states and recovery, derived per rate resource per time step (default 15 minutes), sampled after phase 4 of the step instant:
- `operational`: no shock is active and no shock has ended yet. The queue may be non-empty (normal congestion).
- `disrupted`: a shock window is active
- `recovering`: the shock has ended and the queue is not yet empty
- `restored`: the queue has emptied after a shock; the first such time is the modelled recovery time
Every sample also records the queue length after phase 4. The network view and `/runs/{id}/states` show the queue length alongside the state, so normal congestion before a shock is visible as `operational` with a non-zero queue. After a shock has ended, a resource is `recovering` while its queue is non-empty and `restored` once it is empty; this holds in the gap between two shocks as well.

Capacity guarantee: grants are spaced at least `s ≥ 3600 / r` seconds apart, so no half-open 3600-second window contains more than `r` grants.

### 5.2c Delay decomposition

All values are integer seconds. Let `w = max(scheduled_start, T0)`. The interval `[scheduled_start, sim_start)` of every simulated activity is split into a diagnostic part before `w` and three disruption components after it. The four parts are mutually exclusive and consecutive.

| Part | Interval | Value |
|---|---|---|
| `pre_t0_backlog` (diagnostic, not a component) | `[scheduled_start, w)` | `w − scheduled_start`; 0 when `scheduled_start ≥ T0` |
| `rotation_wait` | `[w, ready)` | `max(0, ready − w)` |
| `outage_hold` | `[max(ready, w), sim_start)` ∩ union of shock windows of the activity's rate resource | measure of that intersection |
| `capacity_queue` | `[max(ready, w), sim_start)` minus the shock windows | `(sim_start − max(ready, w)) − outage_hold` |

The four-part identity holds for every simulated flight, as an exact integer equality with no tolerance:
- `PreT0Backlog + RotationWait + OutageHold + CapacityQueue = Total`, that is `pre_t0_backlog + rotation_wait + outage_hold + capacity_queue = sim_start − scheduled_start`.
- The three post-T0 disruption components are mutually exclusive, nonnegative, and sum exactly to the disruption-attributed portion: `rotation_wait + outage_hold + capacity_queue = Total − PreT0Backlog = sim_start − w`.

Precedence follows the intervals. Time before `ready` is `rotation_wait`, even inside a shock window, because the activity was not yet waiting for a slot. Time at or after `ready` inside a shock is `outage_hold`, even if other requests are queued ahead. All other waiting time is `capacity_queue`.

Pre-T0 backlog is delay that accrued before the run starts, for flights that had not departed by T0. It is a separate, non-disruption diagnostic. It is reported on its own (per flight, and summed per airport-hour). It is excluded from disruption-component attribution and never enters `capacity_queue`. It is identical in S_outage and S_no_outage under the same initial conditions (`sim_start ≥ T0` in both runs), so it cancels in M. It stays inside total departure delay: the validation delay (§8.1) is the total, so the backlog is in both runs and in the observed delay it is compared with. The four parts sum exactly to total delay.

Required tests (Requirement 6.7):
- Every part is an integer ≥ 0, and `outage_hold ≤ sim_start − max(ready, w)`.
- Both identities hold as exact integer equalities, and `pre_t0_backlog` is equal in S_outage and S_no_outage.
- Interval check: rebuild the four interval sets from each result; they are pairwise disjoint and their union is exactly `[scheduled_start, sim_start)`.
- Boundary cases: shock ends exactly at `ready`; shock starts exactly at `sim_start`; `ready` inside a shock; `unit_ready < scheduled_start` (zero rotation wait); a shock overlapping the rotation-wait interval.
- Pre-T0 cases: `scheduled_start < T0` with `ready < T0` (backlog = `T0 − scheduled_start`, nothing from that span in `capacity_queue`); `scheduled_start < T0 < ready` (the span `[T0, ready)` is `rotation_wait`); `scheduled_start ≥ T0` (backlog 0); backlog equal in both runs.
- With an empty shock list, `outage_hold = 0` for every activity.
- The §5.2a worked vector gives the table values.

### 5.3 Interface

```python
def simulate(model: Model, shocks: list[Shock], *, engine_version: str) -> RunResult: ...
# Model: activities, unit_resources, rate_resources, fixed_outcomes (all generic dataclasses)
# RunResult: per-activity sim_start, sim_end, rotation_wait, outage_hold, capacity_queue,
#            pre_t0_backlog, chain_status, availability_basis, event_trace (integer seconds or enum values)
```

`Model` also carries two inputs that are not parameters of `simulate()`: `t0`, the run start in integer seconds, and `state_step`, the resource-state sampling step in seconds (default 900, at least 1). `RunResult.resources` holds one report per rate resource. Its `samples` are `(time, state, queue_length)` at `t0 + k * state_step`, read after phase 4, and its `recovery_times` has one entry per merged shock span: the first sample at or after the span end with no active shock and an empty queue, or `None`.
## 6. Aviation adapter and calibration (`domains/aviation/`)

`adapter.build_model(day_df, params) -> Model` maps flights, tails, and airports to the generic concepts above and emits Entity and Dependency rows (aircraft-rotation and airport-departure-capacity) for the network view.

Rotation chains: flights on the same tail, sorted by (scheduled departure, flight id). For each flight with a previous flight `p` on the same tail, the adapter decides whether the link `p → f` is valid:
- No link exists if the tail is missing (status `no_aircraft_identity`).
- The link is invalid, and the chain breaks, if any of these hold. The reasons are checked and recorded in this fixed order:
  1. `removed_flight`: `p` is cancelled or diverted (removed from the run).
  2. `schedule_overlap`: `f` is scheduled to depart before `p`'s scheduled arrival.
  3. `origin_mismatch`: the destination airport of `p` differs from the origin airport of `f`.
  4. `excluded_row`: the row just before `f` on the tail was excluded by ingestion (§4), so the aircraft may have flown it. Like `removed_flight`, it is recorded alone: nothing is checked against an excluded row.
- `origin_mismatch` is evaluated only against a flight that operates in the run. A removed predecessor is never used as a source of location.
- A valid link requires none of the above, and in particular `p.destination == f.origin`. Only a valid link creates an aircraft-rotation dependency and a `chain_*` status.

Excluded rows that carry a tail number stay in that tail's chain as markers. A marker is not an activity: it has no entity, no dependency, and uses no rate resource. It is placed by its scheduled departure (ties go by id, a marker before a flight), and the next flight on the tail gets the reason `excluded_row` and position `unknown`, so it never links to the flight before the excluded row. A marker before the first flight of a tail breaks that flight too. An excluded row with a tail but no scheduled departure cannot be placed, so every flight on that tail gets `excluded_row`. Excluded rows without a tail change nothing. The adapter takes them as `build(day_df, params, excluded_df)`, and the data-quality report counts markers placed and unplaced next to the breaks by reason.

Every break produces a structured `ChainBreak` record: `flight_id`, `predecessor_id`, `tail`, `reasons` (all that apply, in the fixed order above), and for `origin_mismatch` the two airport codes (`predecessor_destination`, `successor_origin`). Breaks are counted by reason in the data-quality report and returned by the network API. A broken flight gets position status `unknown` with those reasons and `position_airport` null (§5.2b).

The adapter never infers how an aircraft moved between mismatched airports. It does not add a repositioning flight, and it does not treat the successor's origin as the aircraft's location. The mismatch is a data fact and stays visible.

`calibrate.py` derives parameters only from the calibration days (default: Jan 3, 5, 6 and 9, 2023), which exclude Jan 10 to 12, all control days, and late December 2022:
- Departure rate per airport = the configured percentile (default p95) of the airport's actual departures per UTC hour over the calibration days, by linear interpolation rounded half up, floored at 1, as an integer rate per hour (§5.2). The observations are all rows of the calibration days: diverted flights count (they used a slot), cancelled flights do not, rows from different calibration days that share a UTC hour are added together, and only hours with at least one departure are observations. There is no peak floor on the percentile rates. The sensitivity rates (§7) use the same rule with the declared percentiles (default p90 and p99), plus a `peak` variant: the largest count in any single UTC hour on the calibration days, floored at 1. An airport on the incident day with no departure on the calibration days gets the floor rate with classification `assumed`, and is listed by code in `calibrated.assumed_departure_rate_airports`; it has that rate in every table. All other rates are an `inferred` **throughput proxy**, never called capacity. Known bias: normal-day hourly departures are limited by demand, not by the airport, so the proxy probably underestimates the surge rate after a ground stop and the model probably overestimates recovery time. A second bias comes from even spacing: grants are `ceil(3600 / rate)` seconds apart while scheduled departures cluster in the same minute, so the no-outage run queues flights that left on time (see `docs/limitations.md`).
- Minimum turnaround per carrier = the configured percentile (default p10) of (next actual departure − previous actual arrival) for consecutive same-tail flights, bounded by the configured floor and ceiling.
- Results are written into the replay YAML's `calibrated` block, labelled `inferred`, before freezing. The block holds the selected rates, the sensitivity rates (`departure_rate_per_hour_sensitivity`, one table per declared percentile), the assumed-rate airports, the turnaround values, the method text, and the SHA-256 of the normalized files read. Writing is refused once the config is frozen.

## 7. Replay configuration and freezing

`data/config/aviation_2023_replay.yaml` (template in the repo) holds: ground-stop candidate timestamps with sources and the selected values, calibration days, control days and exclusions, calibration percentiles and bounds, calibrated parameters, reporting airports (top 30 by Jan 11 scheduled departures, which uses only the schedule), metric definitions, recovery threshold, cancellation and diversion handling, and dataset hashes.

The same-instant phase order and the queue key (§5.2a) are engine invariants, not tunable parameters. The template keys `model_rules.same_instant_event_order`, `model_rules.event_sort_key`, and `model_rules.queue_priority` only describe them; the schema (task 2.1) must reject any value that differs from §5.2a, The template already lists the five-phase order. The metric keys required by §8 are present in the template as `TODO`, and the schema must require them.

Sensitivity variants are declared in the config before freezing: alternative departure-rate percentiles (default p90 and p99), a `peak` rate variant (the largest hourly departure count seen on the calibration days), and every ground-stop candidate. They run alongside the selected baseline and are reported next to it.
A third kind is a staggered release (`sensitivity_variants.staggered_release`): named airports are released at a stated time and every other airport at the selected end. The template declares the S2 variant (EWR and ATL released at 8:15 a.m. EST). A ground-stop candidate may give only one boundary; the other is null and is never copied from another source. How a one-boundary candidate becomes a runnable variant is decided at the freeze checkpoint (task 11).

Config states: `template` (no frozen record exists) and `frozen` (a frozen record exists). The frozen-config test **skips** in the template state and enforces the hash only once frozen.

Freezing (`runs/freeze.py`):
1. Validate the YAML with pydantic. Refuse to freeze while any ground-stop source id, selected value, rationale, recovery threshold, minimum |D|, or control-day decision is unset or `TODO`.
2. Compute SHA-256 of the canonicalized YAML (sorted keys, normalized whitespace).
3. Run S_outage and S_no_outage, plus the declared sensitivity variants.
4. Write `data/frozen/baseline_2023.json` with the config hash, dataset hashes, engine version, git commit, timestamp, seed, and run ids.
5. Commit the config and the frozen record together, before opening the validation results.

Implemented in `runs/baseline.py` (`python -m eventweft.runs.baseline`). Every run starts at T0 = the selected ground-stop start. One S_no_outage run is made per departure-rate table and one S_outage run per variant (baseline, `rate_p90`, `rate_p99`, `rate_peak`, `ground_stop_S2`, `staggered_ewr_atl`), so variants with the same rates share a no-outage run. Each run is re-run from its stored record and must match byte for byte before the record is written. The runs are stored in `data/frozen/runs/` (SQLite database and write-once result files) and the record lists each run id, result path and result SHA-256. A candidate that gives one boundary only, or starts at another time than T0, is refused.

Test `test_frozen_config.py` fails if the current config hash differs from the frozen record, unless `data/frozen/OVERRIDE.md` exists with a reason and a date.
Schema decisions made in task 2 (`backend/eventweft/config.py`, `runs/freeze.py`):
- `validation.summary_window_utc` is `{start_utc, end_utc}`: both timezone-aware UTC, both on the hour, `end_utc` after `start_utc`. The window is the half-open range of whole hours `[start_utc, end_utc)`. `TODO` is accepted in the template and blocks freezing.
- Approximation note: each ground-stop candidate boundary has a `note`. It is required (not unset or `TODO`) for precision `approximate` and `hour_only`, and optional for `exact_minute`. An unset required note blocks freezing (Requirement 1.3).
- `OVERRIDE.md` format: a non-empty `Reason:` line (not `TODO`) and a `Date:` line with an ISO date (`YYYY-MM-DD`). Without both, the override does not count and the frozen-config test still fails.

## 8. Validation (`validation/`)

### 8.1 Definitions

**Metric names.** Two metrics are reported side by side, always with the cohort counts below.
- **`total excess departure delay minutes`** (raw): departure delay minutes on the incident day minus the control mean, in minutes.
- **`excess departure delay minutes per scheduled departure`** (normalized): the same excess, with every day divided by its own scheduled departures first. It is a system-level delay-burden metric. The denominator includes all scheduled departures, including cancelled flights (and diverted flights), so it measures delay minutes per scheduled slot in the schedule, not the average delay among operated flights. A day with many cancellations has a lower value than the same delay spread over operated flights only.
- v0.1 defines no eligible-only (per operated flight) metric. If one is added, its definition and interpretation must be documented here and in `docs/methodology.md` first.

**Indices.** Airport `a`, day `d` (BTS `FlightDate`, a local date), and local hour index `k` = whole hours from local midnight of `d` to the scheduled departure, rounded down (0 to 24; 24 occurs only for a BTS `2400` value). A flight is bucketed by its **scheduled** departure, so delay is never moved between hours and numerators match denominators. The airport-hour `(a, k)` on the incident day is the UTC hour `h(a, k)` containing local midnight of Jan 11 plus `k` hours. Controls use the same `k`, so alignment is by local clock hour. An airport whose UTC offset is not a whole number of hours is a data-quality failure for that airport.

**Cohorts** for `(a, d, k)`. BTS flags are `Cancelled` and `Diverted`; a cancelled flight is never also diverted.

| Cohort | Definition |
|---|---|
| `Sched` (`N_sched`) | Every scheduled departure from `a` in that bucket, whatever happened to it. A row with no valid scheduled departure time or origin cannot be bucketed and is counted in the data-quality report. |
| `Cancelled` (`N_cancelled`) | `Cancelled = 1`. |
| `Operated` (`N_operated`) | `Sched` minus `Cancelled`: flights that left the gate, including diverted flights. |
| `Diverted` (`N_diverted`) | `Operated` with `Diverted = 1`. |
| `Missing` (`N_missing`) | `Operated`, not diverted, but lacking a required model field or a valid `DepDelayMinutes`. |
| `Op` / eligible (`N_eligible`) | `Operated`, not diverted, with every required field and a valid `DepDelayMinutes`. |

Identities, tested on every airport-hour: `N_sched = N_cancelled + N_operated`; `N_operated = N_diverted + N_missing + N_eligible`. All six counts are displayed alongside every raw and normalized value in the interface and API, for the incident day and each control day, so exclusions are always visible.

**What enters each quantity.**

| Quantity | Included flights | Why |
|---|---|---|
| Delay numerator `X_obs`, `X_mod` (raw and normalized alike) | `Op` only | Only these flights have an observed departure delay and a simulated counterpart. Raw and normalized metrics share this numerator. |
| Normalized denominator | `N_sched` (all of `Sched`) | Traffic volume, including cancellations and diversions, so days with different volumes or disruption are comparable. Agreed decision. |
| Cancelled flights | Denominator only | A cancelled flight has no departure, so no departure delay exists. A null `DepDelayMinutes` is never replaced by 0, and never enters a numerator. |
| Diverted flights | Denominator only | Observed side: counted and reported, but their departure delay is not in `X_obs`. Simulated side: removed from both runs as fixed inputs (Requirement 6.3), so they hold no slot and are absent from `X_mod`. Both sides therefore exclude them. The limitation is shown in the interface: a real diverted flight used a departure slot that the model does not. |
| `Missing` flights | Denominator only | Excluded from both numerators and counted in the data-quality report. |
| Position-unknown "excluded" variant | Removed from `Op` for the numerators only | Denominator unchanged; the cohort counts show how many were removed. |

**Numerators** (departure delay minutes, negatives clipped to 0). Sums are carried in integer seconds and divided by 60 once at the end.
- Observed: `X_obs(a, d, k) = Σ_{f ∈ Op} max(0, DepDelayMinutes_f)`
- Modelled, for run `R ∈ {S_outage, S_no_outage}` on the incident day: `X_mod(a, R, k) = Σ_{f ∈ Op} max(0, delay_f^R)`. For a simulated flight, `delay_f^R = (sim_start − scheduled_start) / 60`, the total delay including `pre_t0_backlog` (§5.2c). For a `FixedOutcome(departed)` flight it is the observed `DepDelayMinutes`.
- This compares simulated departure delay with observed departure delay. No arrival delay is used anywhere in M, D, E, or R.

**`total excess departure delay minutes` (raw).** `C` = control days with decision `retained` or `flagged`.
- `M_raw(a, k) = X_mod(a, S_outage, k) − X_mod(a, S_no_outage, k)`
- `Ā_ctrl_raw(a, k) = (1 / |C|) · Σ_{c ∈ C} X_obs(a, c, k)`; a control day with `N_sched = 0` contributes 0.
- `D_raw(a, k) = X_obs(a, Jan 11, k) − Ā_ctrl_raw(a, k)`
- Control band: `min_c X_obs(a, c, k)` to `max_c X_obs(a, c, k)`.

**`excess departure delay minutes per scheduled departure` (normalized).** Each control day is normalized by its own `N_sched` before any averaging.
- `r_obs(a, d, k) = X_obs(a, d, k) / N_sched(a, d, k)`, undefined when `N_sched = 0`.
- `r_mod(a, R, k) = X_mod(a, R, k) / N_sched(a, Jan 11, k)`. `N_sched` is the same in both runs because removed flights stay in the denominator.
- `C_k = { c ∈ C : N_sched(a, c, k) > 0 }`
- `r̄_ctrl(a, k) = (1 / |C_k|) · Σ_{c ∈ C_k} r_obs(a, c, k)`: the mean of per-day ratios. It is not a ratio of summed minutes to summed departures, and days are not weighted by volume. Undefined when `C_k` is empty.
- `D_norm(a, k) = r_obs(a, Jan 11, k) − r̄_ctrl(a, k)`
- `M_norm(a, k) = r_mod(a, S_outage, k) − r_mod(a, S_no_outage, k) = M_raw(a, k) / N_sched(a, Jan 11, k)`
- Control band: `min` to `max` of `r_obs(a, c, k)` over `C_k`.

**Errors**, computed separately for raw and normalized values:
- `E = M − D` and `R = D − M`.
- Percentage error `E / D` only where `|D|` exceeds the configured minimum (separate minimums for raw and normalized); otherwise null.

**Undefined is not zero.** An undefined value is stored as null with a reason, shown as "undefined", and counted in the results. It never enters a sum or mean as 0.

**Aggregates** (network, reporting-airport subset, or a window of hours). For a set `S` of airport-hours, raw values add. Normalized values are pooled within each day first: `X(S, d) = Σ X_obs`, `N(S, d) = Σ N_sched`, `r_obs(S, d) = X(S, d) / N(S, d)`. The control mean is then taken over days with `N(S, c) > 0`, so the control normalization stays per day. `M_norm(S) = M_raw(S) / N(S, Jan 11)`. Normalized airport-hour values are never averaged to build an aggregate. "Network" means every airport in the ingested data. For a UTC hour `h`, `S_h` = all `(a, k)` with `h(a, k) = h`.

**Position-unknown variant.** The "excluded" variant removes flights with position status `unknown` (§5.2b) from `Op` for all numerators. Denominators are unchanged.

Implementation (`validation/`, task 12): the variant applies to the incident day and to every control day, so D compares like with like. A control day has no run, so its position statuses come from the adapter chain rules run on that day (the statuses do not depend on the departure rates). The incident-day statuses are checked against the stored runs' chain statuses. Cohort counts do not change; the number of eligible flights removed is reported with each value. Percentage error uses the configured minimum on whatever |D| it divides, airport-hour or aggregate. The airport-hour `(a, k)` of an hour before the summary window is kept in the hourly series (`in_window` false); only totals, peak and recovery use `W`. Each ValidationRecord holds both position variants, the observed and modelled panels as separate sections, and is stored in `data/validation/` (SQLite and write-once results files) apart from the read-only `data/frozen/` runs.

### 8.2 Summary metrics

Over the summary window `W` (contiguous UTC hours, set in the config before freezing):
- Totals over `W`: `Σ_{h ∈ W} M` and `Σ_{h ∈ W} D` for `total excess departure delay minutes`, and the pooled values of §8.1 for `excess departure delay minutes per scheduled departure`.
- Peak hour: the hour in `W` with the largest network `D`, earliest hour on ties; raw and normalized each have their own peak.
- Recovery time: the start of the first hour `h0 ≥` the hour containing T0 such that `D(h0) < θ` and `D(h0 + 1) < θ`, both hours in `W`; null if none. Raw and normalized have separate thresholds `θ`. The same rule on `M` gives the modelled recovery hour.

Required replay-config keys (all `TODO` in the template until chosen, and each blocks freezing): `validation.summary_window_utc`, the raw and normalized recovery thresholds, and the raw and normalized minimum |D|.

### 8.3 Observed delay-cause diagnostic and modelled components

Primary validation compares simulated departure delay with observed departure delay (§8.1). BTS cause codes describe arrival delay, and BTS fills them only for flights that arrive 15 or more minutes late. Departure and arrival delay are not interchangeable, so v0.1 makes **no numerical comparison** between BTS cause minutes and modelled components. No difference, ratio, or error is computed between them.

Two separate panels, with different labels and no shared axis:
- **Observed BTS delay-cause diagnostic** (`causes.py`, label `observed`): cause minutes (`CarrierDelay`, `WeatherDelay`, `NASDelay`, `SecurityDelay`, `LateAircraftDelay`) aggregated by destination airport and actual arrival hour, as Jan 11 minus the control mean, with the control band. Weather, carrier, and security are labelled `not attributed`. `NASDelay` and `LateAircraftDelay` are shown as observed indicators only. The panel states that NAS covers more than ground stops, that a late-aircraft code does not show where the original delay began, and that the values are not causal proof.
- **Modelled delay components** (label `modelled`): `pre_t0_backlog`, `rotation_wait`, `outage_hold`, and `capacity_queue`, summed by origin airport and scheduled departure hour, for each run and for M. These come from departure delay and use the departure-side buckets of §8.1.

Modelled arrival (`departure + scheduled block time`) remains an `assumed` rule for the network view. It is not used in any validation metric.

Numerical late-aircraft attribution is out of scope for v0.1 and deferred. It is not a v0.1 metric. Until a defensible method is defined, reviewed, and added to this document, no code may combine the two panels or compute any quantity from `LateAircraftDelay` or `NASDelay` against modelled components.

## 9. API (FastAPI)

| Method | Path | Returns |
|---|---|---|
| GET | `/incidents`, `/incidents/{id}` | Incident with window and ground-stop claims |
| GET | `/incidents/{id}/claims` | Claims with classification, sources, excerpts |
| GET | `/incidents/{id}/timeline` | Timeline events in UTC order, with original text and zone |
| GET | `/incidents/{id}/network?level=airport` | Airport nodes and aggregated dependency edges |
| GET | `/incidents/{id}/network/airport/{iata}` | Flights at that airport and their dependencies |
| GET | `/incidents/{id}/network/tail/{tail}` | One rotation chain, observed vs simulated |
| GET | `/scenarios`, `/runs/{id}` | Scenarios; run record |
| POST | `/scenarios/{id}/runs` | Executes a run, returns the run record |
| POST | `/validation` | Body: outage and no-outage run ids; creates a ValidationRecord |
| GET | `/validation/{record_id}` | M, D, E per airport-hour (`total excess departure delay minutes` and `excess departure delay minutes per scheduled departure`) with the six cohort counts, summary, observed cause diagnostic, modelled components, control-day decisions, limitations |
| GET | `/runs/{id}/states` | Per-airport resource states over time, each with its queue length |

Added in task 13: `GET /incidents/{id}/sources`, `GET /validation` (every record, fixed order, never ranked), `GET /validation/{id}/airport-hours?airport=` (M, D, E and the control band per airport-hour; needs `data/validation/`), `GET /validation/{id}?panels=false`, and `POST /scenarios/{id}/runs` for the two live scenarios (`live-s-outage`, `live-s-no-outage`; frozen scenarios are not re-run). `POST /validation` compares two stored runs and stores the record in the runtime database; the same frozen pair gives the same results bytes as the committed bundle. Views that need an optional artifact answer 404 with the command that regenerates it. Label use: observed is a BTS value, a count, or a control value, mean or band; modelled is a run total, a parameter, a threshold or a queue length; attributed_model is M and a modelled delay component; attributed_data is D and NAS or late-aircraft minutes; not_attributed is weather, carrier or security minutes; residual is E, R and the percentage error. Responses are gzip-compressed (GZipMiddleware). The network, airport drill-down and validation responses are built once and kept in memory, compressed, keyed by the config hash and the dataset hashes (validation: the committed-data hashes and the record's results SHA-256), so a changed file is never served from a stale entry.

Added in task 13: `GET /incidents/{id}/sources`, `GET /validation` (every record, fixed order, never ranked), `GET /validation/{id}/airport-hours?airport=` (M, D, E and the control band per airport-hour; needs `data/validation/`), `GET /validation/{id}?panels=false`, and `POST /scenarios/{id}/runs` for the two live scenarios (`live-s-outage`, `live-s-no-outage`; frozen scenarios are not re-run). `POST /validation` compares two stored runs and stores the record in the runtime database; the same frozen pair gives the same results bytes as the committed bundle. Views that need an optional artifact answer 404 with the command that regenerates it. Label use: observed is a BTS value, a count, or a control value, mean or band; modelled is a run total, a parameter, a threshold or a queue length; attributed_model is M and a modelled delay component; attributed_data is D and NAS or late-aircraft minutes; not_attributed is weather, carrier or security minutes; residual is E, R and the percentage error. Responses are gzip-compressed (GZipMiddleware). The network, airport drill-down and validation responses are built once and kept in memory, compressed, keyed by the config hash and the dataset hashes (validation: the committed-data hashes and the record's results SHA-256), so a changed file is never served from a stale entry.

Every numeric field is returned as `{ "value": …, "label": "observed|modelled|attributed_model|attributed_data|not_attributed|residual" }`.

## 10. Interface (Next.js + React Flow)

Visual direction: midnight navy and charcoal background, electric cyan primary accent, burnt orange secondary accent, amber and red for warnings. Subtle forensic-archive atmosphere, no cartoon Halloween elements.

1. **Incident Overview:** description, date, key sources, key event timeline, and the headline M vs D result once a validation record exists.
2. **Evidence and Timeline:** claim list with classification chips and source links; a UTC timeline of the incident with local-time tooltips; candidate ground-stop timestamps shown side by side.
3. **Dependency Network:** airport-level graph sized by scheduled departures, with edges for aircraft flows. Each airport shows its resource state and queue length. Click an airport to see its flights; click a flight to see its tail chain with observed and simulated times. Selecting an edge shows type, parameters, classification, and evidence.
4. **Simulation and Validation:** controls to run the ground-stop scenario and the no-ground-stop baseline separately or load the frozen runs, each run record, airport state over time (operational, disrupted, recovering, restored) with the queue length, and a per-airport time series of M and D with the control band; aggregate cards (each carrying its label); the observed delay-cause diagnostic and, separately, the modelled delay components (§8.3); the six cohort counts beside every metric; and a limitations panel listing assumed rules and excluded control days. Misses are shown with the same prominence as matches.

Label colours are fixed: observed, modelled, attributed, not attributed, and residual each have their own colour and a text label, never colour alone.

## 11. Testing strategy

- **Unit:** time conversion including `2400` and midnight crossing, chain building, calibration, metrics.
- **Property-based (Hypothesis), on generated synthetic models:**
  - identical inputs give identical outputs
  - no negative delay or delay component
  - the delay parts (`pre_t0_backlog` and the three components) are integers, each ≥ 0, satisfy both exact identities, and form four disjoint intervals covering `[scheduled_start, sim_start)` (§5.2c)
  - shuffling the order of activities, units, resources, and shocks in the input gives byte-identical results and `event_trace` (§5.2a)
  - no outcome depends on the number of Hypothesis examples or on the active profile
  - no dependency references a missing entity
  - running a child scenario leaves the parent scenario and run records byte-identical
  - every accepted claim has a valid source
  - every timestamp is UTC-aware
  - a removed activity never appears in a simulated chain
  - an empty shock list gives M = 0 everywhere
  - no rate resource grants more than `rate` starts in any 60-minute window
  - re-running from a stored run record (initial conditions + parameters) gives byte-identical results
  - every run record contains the engine version and the full parameter set
  - timeline events are returned in chronological UTC order
- **Rotation continuity (unit and property):** a hand-built fixture with a valid link (`A→B`, then `B→C`) and an invalid link (`A→B`, then `C→D`). Tests: the valid link creates a rotation dependency and a `chain_*` status; the mismatched link creates no dependency, gives status `unknown` with reason `origin_mismatch`, `position_airport` null, and a `ChainBreak` record with both airport codes; a flight with several applicable reasons lists them in the fixed order; a mismatch after a removed flight reports only `removed_flight`; a missing tail gives `no_aircraft_identity`; the data-quality counts by reason match the fixture. Property: in any generated schedule, every emitted rotation dependency and every `chain_*` status has `predecessor.destination == successor.origin`, and no break is silently dropped.
- **Cohorts and metrics (unit and property):** a fixture with a cancelled flight (null delay), a diverted flight, and a flight missing `DepDelayMinutes`. Tests: the cohort identities of §8.1 hold; a cancelled flight changes only `N_sched` and `N_cancelled`, and its delay is never imputed as 0; a diverted flight changes `N_sched`, `N_operated`, and `N_diverted` but no numerator; raw and normalized values use the same numerator set; the simulated cohort equals the observed cohort for the same flights.
- **Event tie-breaking (unit and property):** every event id `(kind, entity_id, ordinal)` in a run is unique, including repeated events for one entity; `event_trace` serializes to the canonical field order and is byte-identical across input shuffles; two requests with equal `ready` and `scheduled_start` are ordered by id; two shocks with the same boundary and two resources granting at the same instant appear in `event_trace` in (resource_id, shock_id) order; the trace is identical for every shuffle of the inputs; ids that differ only in case or digit width order by code point.
- **Pre-T0 backlog:** the cases listed in §5.2c.
- **Synthetic scenario (first checkpoint):** two airports, several aircraft, simultaneous ready times, a ground stop ending at the same instant as a release, one removed flight. Expected departure times and delay components are hand-computed and committed in the test. It includes the §5.2a worked vector and one case for each same-instant rule listed there (shock end vs request, shock start vs request, release with `min_gap = 0`, equal keys broken by id, two rate resources granting at the same instant).
- **Synthetic non-aviation test** (`tests/unit/test_engine_domain_agnostic.py`, markers `engine` and `synthetic`): a model built only from engine dataclasses, using non-aviation vocabulary, for example a laboratory where samples (activities) run on analyzers (unit resources with a cleaning gap) and enter through a shared loading dock (rate resource) that a power outage (shock) blocks. It needs at least two units with `min_gap > 0` and a non-zero `rotation_wait`, one shared rate resource, a shock ending at the instant a unit is released, one removed activity, and one `FixedOutcome(departed)`. Expected values are hand-computed and committed. The test proves independence in three ways:
  1. It runs the model in a subprocess where `eventweft.domains` is made unimportable, then asserts that no module whose name starts with `eventweft.domains` was loaded.
  2. It parses every module under `engine/` and fails if any identifier, attribute, or string constant contains an aviation term (`flight`, `aircraft`, `tail`, `airport`, `departure`, `arrival`, `notam`, `bts`, `faa`, `iata`). The generic delay names `rotation_wait`, `outage_hold`, and `capacity_queue` are allowed.
  3. It checks the decomposition, determinism, and input-shuffle properties on this model, so the guarantees hold without the aviation adapter.
- **Hand-built aviation fixture:** a 1-day, 3-airport schedule in BTS format, used before the real 11-day dataset.
- **Integration:** end-to-end on the hand-built fixture.
- **Guards:** the engine-isolation test, the non-aviation test above, and the frozen-config test.

### 11.1 Hypothesis profiles and test selection

Registration and selection live in one place, `backend/tests/conftest.py`, so every test directory shares them.

| Profile | `max_examples` | `deadline` | `derandomize` | Used by |
|---|---|---|---|---|
| `fast` | 25 | none | true | on-save hooks, default when `HYPOTHESIS_PROFILE` is unset |
| `full` | 500 | none | false | checkpoints and release |

- `conftest.py` registers both profiles with `settings.register_profile`, reads `HYPOTHESIS_PROFILE` (default `fast`), and loads it with `settings.load_profile`. An unknown name stops the run with a usage error. It never falls back silently.
- The environment variable is the only supported selector. The `--hypothesis-profile` option is not used.
- `pytest_report_header` prints the active profile and its `max_examples`, so a checkpoint log shows which profile ran.
- No test sets `max_examples` or `derandomize` itself, because that would override the profile. A guard test scans `backend/tests/` for those arguments outside `conftest.py`.
- `tests/unit/test_hypothesis_profiles.py` asserts that both profiles are registered with the values above and that the active settings match the environment variable.
- Deadlines are off because simulation time varies between machines. Failures print the reproduction blob.

Test selection uses markers, not `-k` name matching, because `-k` silently stops selecting a test when a file is renamed.
- `backend/pytest.ini` declares the markers `engine`, `adapter`, `runs`, `validation`, `synthetic`, `evidence`, `ingest`, and `config`, and sets `--strict-markers --strict-config`.
- Every test module sets `pytestmark` with at least one of them. A `pytest_collection_modifyitems` hook in `conftest.py` fails the session if a collected test has none.
- Hooks select with `-m`: the engine hook uses `engine or adapter or runs or validation or synthetic`, and the schema hook uses `evidence or ingest`.
- pytest exits with code 5 when no test is selected. Hook commands treat code 5 as a failure and print "no tests selected", so an empty selection is never reported as a pass.
- `scripts/check_test_selection.py` reads the `-m` expressions from `.kiro/hooks/eventweft-hooks.json`, runs `pytest --collect-only -q -m <expr>` for each, and fails if any expression collects zero tests. It runs at each checkpoint, and after the first tests for each area exist (tasks 3 and 9).

## 12. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Early-January calibration days still affected by holiday operations | Calibration days are config; reviewed and documented before freezing |
| Control day with unusual weather or disruption | Weather and disruption check task; documented exclusion in config |
| Effects of the overnight outage before the ground-stop start | Out of the modelled window; stated in limitations |
| Model under-reproduces observed excess because cancellations relieve congestion | Report as a known limitation; revisit when cancellation rules are added |
| Large network graph is unreadable | Airport-level aggregation by default; drill-down for detail |
| Throughput proxy biases recovery time | Labelled as proxy; p90/p99 sensitivity variants declared before freezing |
| False precision in ground-stop times | Source wording and precision stored; every candidate run as a sensitivity variant |
| position_unknown flights distort results | Counted by reason, displayed, and validation reported with and without them |
| Removed diverted and cancelled flights free slots that real flights used | Counts reported per airport-hour; stated in the limitations panel |
| Departure and arrival delay confused | Validation uses departure delay only; BTS cause codes are an observed diagnostic with no numerical link to modelled components (§8.3) |
