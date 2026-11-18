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

The normalized Parquet for the 9 required days is committed so judges can run the app without downloading BTS data. Raw downloads stay out of git, with download steps in `docs/data.md`.

## 3. Data model

SQLAlchemy models; PostgreSQL in docker-compose, SQLite allowed for tests. Flight-level data stays in Parquet; the database holds investigation objects.

| Object | Key fields |
|---|---|
| Incident | id, name, description, scope, window_start_utc, window_end_utc |
| Source | id, title, publisher, url, source_type (primary/secondary), retrieved_on |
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
- No other function may write `Claim.classification`.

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

Output: one Parquet file per day plus `manifest.json` with each file's SHA-256 and row count.

## 5. Generic engine (`engine/`)

### 5.1 Concepts

| Concept | Meaning | Aviation mapping (adapter only) |
|---|---|---|
| Activity | Work with scheduled start, duration, required resources | Flight (start = scheduled departure, duration = scheduled block time) |
| UnitResource | Used by one activity at a time, with a minimum gap between uses | Aircraft (tail), gap = minimum turnaround |
| RateResource | Grants starts at a limited rate | Airport departures, rate = departures per hour |
| Shock | A RateResource or UnitResource is unavailable in a time window | Ground stop: all airport departure resources unavailable |
| FixedOutcome | Activity whose outcome is given, not simulated | Flights departed before T0; cancelled or diverted flights (removed) |

The engine package never imports `domains/`. A test parses every module under `engine/` and fails on any `domains` import.

### 5.2 Algorithm (SimPy, deterministic)

```
for each activity a (sorted by scheduled_start, id):
    if a is FixedOutcome(departed): sim_start = observed_start
    elif a is FixedOutcome(removed): skip; break the chain; flag the next activity on its UnitResource
                                      as position_unknown (available at scheduled start, by configured assumption)
    else:
        unit_ready = prev_on_unit.sim_end + unit.min_gap   (or a.scheduled_start if first in chain)
        ready      = max(a.scheduled_start, unit_ready)
        wait until ready
        request RateResource slot with priority (ready, scheduled_start, id)
        slot is blocked while any shock window is active
        sim_start = time slot is granted; slot is then held for 60 / rate minutes
    sim_end = sim_start + a.duration
```

Delay decomposition, which always sums exactly:
- `rotation_wait = max(0, unit_ready − scheduled_start)`
- `slot_wait = sim_start − ready`
- `outage_hold = length of [ready, sim_start] ∩ shock windows`
- `capacity_queue = slot_wait − outage_hold`
- `total_delay = sim_start − scheduled_start = rotation_wait + outage_hold + capacity_queue`

The run starts at T0 = ground-stop start. Flights with an observed departure before T0 are FixedOutcome(departed), with end time = observed departure + scheduled block time (no observed arrival after T0 is used).

Determinism: no randomness in v0.1; the seed is recorded as `null`. All ordering uses explicit sort keys.

### 5.2a Event scheduling in SimPy

The pseudocode above describes outcomes; the implementation is concurrent SimPy processes competing for shared resources, so simultaneous events need a fixed order.

- One process per activity, created in (scheduled_start, id) order. One process per shock.
- Each rate resource is a `simpy.PriorityResource(capacity=1)`; holding it for 60 / rate minutes spaces grants.
- A shock is a blocker that holds the rate resource from shock start to shock end. A departure already holding the slot at shock start finishes its hold (at most 60 / rate minutes); this is documented as an assumption.
- Same-instant ordering is enforced by scheduling events with explicit priorities: (1) shock end, (2) arrivals and slot releases, (3) slot requests. Requests carry priority key (ready_time, scheduled_start, activity_id).
- At the instant a shock ends, the freed slot goes to the highest-priority waiting request.
- The synthetic test fixture (design §11) pins these rules with hand-computed expected times before any BTS data is used.

### 5.2b Removed flights and aircraft position

Removing a cancelled or diverted flight leaves the model unable to establish where that aircraft is. The model does not move the aircraft: it breaks the chain and flags the tail's next flight `position_unknown`. Under the configured assumption, that flight's aircraft is available at its scheduled departure. These flights are counted, shown in the network view, and validation is reported with and without them.

Resource states and recovery, derived per rate resource per time step (default 15 minutes):
- `operational`: no active shock and an empty queue
- `disrupted`: a shock window is active
- `recovering`: the shock has ended and the queue is not yet empty
- `restored`: the queue has emptied after a shock; the first such time is the modelled recovery time

Capacity guarantee: slot grants are spaced at least 60 / rate minutes apart, so no window of 60 minutes can contain more than `rate` grants.

### 5.3 Interface

```python
def simulate(model: Model, shocks: list[Shock], *, engine_version: str) -> RunResult: ...
# Model: activities, unit_resources, rate_resources, fixed_outcomes (all generic dataclasses)
# RunResult: per-activity sim_start, sim_end, rotation_wait, outage_hold, capacity_queue
```

## 6. Aviation adapter and calibration (`domains/aviation/`)

`adapter.build_model(day_df, params) -> Model` maps flights, tails, and airports to the generic concepts above and emits Entity and Dependency rows (aircraft-rotation and airport-departure-capacity) for the network view.

Rotation chains: consecutive flights on the same tail, sorted by scheduled departure. A chain breaks on a missing tail, a schedule overlap, or a removed flight; every break is counted.

`calibrate.py` derives parameters only from the calibration days (default: Jan 3, 5, 6 and 9, 2023), which exclude Jan 10 to 12, all control days, and late December 2022:
- Departure rate per airport = the configured percentile (default p95) of observed departures per UTC hour, with a floor of 1. This is an `inferred` **throughput proxy**, never called capacity. Known bias: normal-day hourly departures are limited by demand, not by the airport, so the proxy probably underestimates the surge rate after a ground stop and the model probably overestimates recovery time. Sensitivity variants (§7) test this.
- Minimum turnaround per carrier = the configured percentile (default p10) of (next actual departure − previous actual arrival) for consecutive same-tail flights, bounded by the configured floor and ceiling.
- Results are written into the replay YAML's `calibrated` block, labelled `inferred`, before freezing.

## 7. Replay configuration and freezing

`data/config/aviation_2023_replay.yaml` (template in the repo) holds: ground-stop candidate timestamps with sources and the selected values, calibration days, control days and exclusions, calibration percentiles and bounds, calibrated parameters, reporting airports (top 30 by Jan 11 scheduled departures, which uses only the schedule), metric definitions, recovery threshold, cancellation and diversion handling, and dataset hashes.

Sensitivity variants are declared in the config before freezing: alternative departure-rate percentiles (default p90 and p99) and every ground-stop candidate. They run alongside the selected baseline and are reported next to it.

Config states: `template` (no frozen record exists) and `frozen` (a frozen record exists). The frozen-config test **skips** in the template state and enforces the hash only once frozen.

Freezing (`runs/freeze.py`):
1. Validate the YAML with pydantic. Refuse to freeze while any ground-stop source id, selected value, rationale, recovery threshold, minimum |D|, or control-day decision is unset or `TODO`.
2. Compute SHA-256 of the canonicalized YAML (sorted keys, normalized whitespace).
3. Run S_outage and S_no_outage, plus the declared sensitivity variants.
4. Write `data/frozen/baseline_2023.json` with the config hash, dataset hashes, engine version, git commit, timestamp, seed, and run ids.
5. Commit the config and the frozen record together, before opening the validation results.

Test `test_frozen_config.py` fails if the current config hash differs from the frozen record, unless `data/frozen/OVERRIDE.md` exists with a reason and a date.

## 8. Validation (`validation/`)

For each reporting airport and UTC hour h, and for the network total:

- `S_outage(h)`, `S_no_outage(h)` = total simulated departure delay minutes in hour h.
- `M(h) = S_outage(h) − S_no_outage(h)`
- `A_jan11(h)` = observed departure delay minutes (negatives clipped to 0) for flights that operated.
- `A_control(h)` = mean over the included control days of the same quantity, aligned by **local clock hour** at the airport, then converted to the Jan 11 UTC hour.
- `D(h) = A_jan11(h) − A_control(h)`, with a variability band from the control days' min and max.
- `E(h) = M(h) − D(h)` (signed model error) and `R(h) = D(h) − M(h)` (observed excess not reproduced); percentage error = E / D where |D| > the configured minimum.
- Every delay metric is reported twice: total minutes, and minutes per scheduled departure in that airport-hour (scheduled departures include cancelled flights). The per-departure version separates traffic-volume differences between days from disruption intensity.

Summary metrics: total excess delay minutes (M and D), hour of peak excess, recovery time (first hour after which excess stays below the threshold for two consecutive hours), and late-aircraft contribution.

Delay-cause comparison (`causes.py`), titled in the interface "Approximate mechanism comparison — not causal proof". BTS cause minutes exist only for flights arriving 15+ minutes late, so both sides are aligned on arrivals:
- Modelled: each flight's delay components are carried to its modelled arrival (arrival = departure + block, so components carry unchanged); only flights with modelled arrival delay ≥ 15 minutes count; aggregate by destination airport and modelled arrival hour.
- Observed: cause minutes aggregated by destination airport and actual arrival hour, Jan 11 minus the control mean.
- Modelled `rotation_wait` excess vs observed `LateAircraftDelay` excess (Jan 11 − control mean).
- Modelled `outage_hold + capacity_queue` excess vs observed `NASDelay` excess.
- Weather, carrier, and security minutes are reported as `not attributed`.
- The results state that this mapping is approximate: NAS covers more than ground stops, and BTS assigns causes by arrival delay.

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
| GET | `/validation/{record_id}` | M, D, E per airport-hour, summary, causes, control-day decisions, limitations |
| GET | `/runs/{id}/states` | Per-airport resource states over time |

Every numeric field is returned as `{ "value": …, "label": "observed|modelled|attributed_model|attributed_data|not_attributed|residual" }`.

## 10. Interface (Next.js + React Flow)

Visual direction: midnight navy and charcoal background, electric cyan primary accent, burnt orange secondary accent, amber and red for warnings. Subtle forensic-archive atmosphere, no cartoon Halloween elements.

1. **Incident Overview:** description, date, key sources, key event timeline, and the headline M vs D result once a validation record exists.
2. **Evidence and Timeline:** claim list with classification chips and source links; a UTC timeline of the incident with local-time tooltips; candidate ground-stop timestamps shown side by side.
3. **Dependency Network:** airport-level graph sized by scheduled departures, with edges for aircraft flows. Click an airport to see its flights; click a flight to see its tail chain with observed and simulated times. Selecting an edge shows type, parameters, classification, and evidence.
4. **Simulation and Validation:** controls to run the ground-stop scenario and the no-ground-stop baseline separately or load the frozen runs, each run record, airport state over time (operational, disrupted, recovering, restored), and a per-airport time series of M and D with the control band; aggregate cards (each carrying its label); the delay-cause comparison; and a limitations panel listing assumed rules and excluded control days. Misses are shown with the same prominence as matches.

Label colours are fixed: observed, modelled, attributed, not attributed, and residual each have their own colour and a text label, never colour alone.

## 11. Testing strategy

- **Unit:** time conversion including `2400` and midnight crossing, chain building, calibration, metrics.
- **Property-based (Hypothesis), on generated synthetic models:**
  - identical inputs give identical outputs
  - no negative delay or delay component
  - the delay components sum to the total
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
- **Synthetic scenario (first checkpoint):** two airports, several aircraft, simultaneous ready times, a ground stop ending at the same instant as a release, one removed flight. Expected departure times are hand-computed and committed in the test.
- **Hand-built aviation fixture:** a 1-day, 3-airport schedule in BTS format, used before the real 9-day dataset.
- **Integration:** end-to-end on the hand-built fixture.
- **Hypothesis profiles:** `fast` (on save, few examples) and `full` (checkpoints and release).
- **Guards:** the engine-isolation test and the frozen-config test.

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
| position_unknown flights distort results | Counted, displayed, and validation reported with and without them |
