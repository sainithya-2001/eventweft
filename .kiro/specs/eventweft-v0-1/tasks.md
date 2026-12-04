# Implementation Plan — EVENTWEFT v0.1

Work one task at a time. Checkpoint A must pass before any real BTS data is used.

## Phase 1 — Prove the engine on data we control

- [x] 1. Project scaffolding
  - Create the repository structure from design §2: README with run instructions, `.gitignore` (gitignore `data/raw/`, secrets, and tool caches such as `.hypothesis/` and `__pycache__`; never `.kiro/`), an open-source LICENSE, docker-compose (PostgreSQL, API, frontend), backend and frontend skeletons.
  - Test configuration per design §11.1: `backend/pytest.ini` with `--strict-markers --strict-config` and the markers `engine`, `adapter`, `runs`, `validation`, `synthetic`, `evidence`, `ingest`, `config`; `backend/tests/conftest.py` registering Hypothesis profiles `fast` and `full`, loading the one named by `HYPOTHESIS_PROFILE` (default `fast`, error on unknown), printing it in the report header, and failing collection for any test without an area marker.
  - `tests/unit/test_hypothesis_profiles.py` (registered values, active profile matches the variable, no per-test `max_examples` or `derandomize`), run under both profiles.
  - `scripts/check_test_selection.py` per design §11.1. It is written here; it can only pass for an area once that area has tests (see tasks 3, 9, and the checkpoints).
  - Update `.kiro/hooks/eventweft-hooks.json` to select with `-m` and to fail on pytest exit code 5.
  - _Requirements: 12.1, 13.6, 14.1_

- [x] 2. Replay configuration schema
  - [x] 2.1 Pydantic model for `aviation_2023_replay.yaml` (design §7), including ground-stop candidates with original wording, precision, and approximation note, sensitivity variants, and control-day decisions. Require the §8 metric keys (summary window, raw and normalized recovery thresholds, raw and normalized minimum |D|), the `delay_cause_diagnostic` block, and reject any `same_instant_event_order`, `event_sort_key`, or `queue_priority` that differs from design §5.2a.
  - [x] 2.2 Canonical YAML hashing (SHA-256) and the template/frozen state check.
  - [x] 2.3 Freeze preconditions: refuse to freeze while any source id, selected value, rationale, threshold, or control-day decision is unset or `TODO`.
  - _Requirements: 1.2–1.4, 1.7, 7.1, 7.10_

- [x] 3. Generic engine
  - [x] 3.1 Generic dataclasses: Activity, UnitResource, RateResource, Shock, FixedOutcome, Model, RunResult, with integer-second times and model validation (duplicate ids, `start < end`, duration ≥ 1, rate 1 to 3600, unit-resource shocks rejected).
  - [x] 3.2 `simulate()` per design §5.2 and §5.2a: SimPy as the clock, one coordinator, the five-phase order, request keys, half-open shocks, `ceil(3600 / rate)` spacing, canonical input ordering. Do not use `Resource` or `PriorityResource` for ordering.
  - [x] 3.3 Chain status and availability basis per design §5.2b; removed activities break the chain and never move the unit. The adapter maps these to position status in task 6.2.
  - [x] 3.4 Resource states (operational, disrupted, recovering, restored) and modelled recovery time.
  - [x] 3.5 Engine-isolation test: no module under `engine/` imports `domains`.
  - [x] 3.6 Delay decomposition per design §5.2c, with `pre_t0_backlog` reported separately and never in `capacity_queue`, and the required tests listed there (non-negative integers, both exact identities, four disjoint intervals covering `[scheduled_start, sim_start)`, boundary and pre-T0 cases).
  - [x] 3.7 Unique event ids, the canonical sort key and `event_trace` serialization per design §5.2a, with the tie-breaking tests listed in design §11.
  - [x] 3.8 Run `scripts/check_test_selection.py` for the engine hook expression and confirm it collects tests.
  - _Requirements: 5.1–5.3, 6.4, 6.5, 6.7–6.15, 13.3, 13.7_

- [x] 4. Synthetic scenario tests
  - [x] 4.1 Aviation-flavoured scenario: two airports, several aircraft, simultaneous ready times, a ground stop ending at the same instant as a slot release, and one removed flight. Include the design §5.2a worked vector and one case per same-instant rule. Hand-compute the expected departure times and delay components, commit them in the test, and make it pass.
  - [x] 4.2 Non-aviation test `tests/unit/test_engine_domain_agnostic.py` per design §11: laboratory model, `domains` blocked in a subprocess, aviation-term scan of `engine/`, hand-computed expected values, decomposition, determinism, and input-shuffle checks.
  - _Requirements: 5.4, 6.4, 6.8, 13.4, 13.5_

- [x] 5. Engine property tests (Hypothesis, synthetic models)
  - Determinism; shuffled input order gives byte-identical results; no negative delays or components; delay parts are integers that satisfy both exact identities and tile the delay interval, including `pre_t0_backlog`; event order and `event_trace` are independent of input order; an empty shock list gives zero outage hold and M = 0; a removed activity never appears in a chain; no rate resource exceeds its rate in any 60-minute window.
  - _Requirements: 6.7, 6.9, 6.12, 13.1, 13.2_

- [x] 6. Aviation adapter on a hand-built fixture
  - [x] 6.1 Write a 1-day, 3-airport schedule in BTS column format by hand (a few tails, one cancellation, one missing tail number).
  - [x] 6.2 `adapter.build_model`: flights → activities, tails → unit resources, airports → rate resources. Rotation links are valid only when predecessor destination equals successor origin (design §6); invalid links break the chain with a structured `ChainBreak` (reasons `removed_flight`, `schedule_overlap`, `origin_mismatch`, in that order) and no inferred movement. Position status and availability basis per design §5.2b (`position_airport` null unless a chain status allows it), and `position_unknown` flags counted by reason. Test that no `unknown` status ever carries a location or the word confirmed.
  - [x] 6.4 Rotation continuity tests (design §11): valid and mismatched links, multi-reason ordering, mismatch after a removed flight, missing tail, counts by reason, and the property that every rotation dependency has matching destination and origin. The hand-built fixture (6.1) must include a valid and a mismatched link.
  - [x] 6.3 Emit Entity and Dependency rows; property test that every dependency references existing entities.
  - _Requirements: 4.1–4.6, 6.2–6.4, 6.13, 6.14, 13.7_

- [x] 7. Runs and reproducibility on the fixture
  - [x] 7.1 Immutable Scenario, RunRecord (initial conditions + parameters), and ModelParameter storage, with `parent_id` on scenarios.
  - [x] 7.2 Run the ground-stop and no-ground-stop scenarios on the fixture and compute M.
  - [x] 7.3 Property tests: a child scenario leaves parent records byte-identical; re-running from a stored run record reproduces identical results; every run record holds the engine version and full parameter set.
  - _Requirements: 6.1, 7.5–7.8, 13.1_

- [ ] **Checkpoint A** — Tasks 1–7 pass with `HYPOTHESIS_PROFILE=full`, and the test header in the log shows `full`. `scripts/check_test_selection.py` passes for the engine hook. Record in the Kiro notes what the synthetic tests caught.

## Phase 2 — Real data, evidence, and validation

- [x] 8. Evidence layer
  - [x] 8.1 Source, Claim, ClaimSource, ClaimAudit, and TimelineEvent models.
  - [x] 8.2 `evidence/service.py`: reject claims without sources; `set_classification` with audit and the confirmed-upgrade rule.
  - [x] 8.3 `data/seed/evidence.yaml`: ~10 curated claims, including every ground-stop candidate with original wording and precision; key timeline events.
  - [x] 8.4 Property tests: every accepted claim has a valid source; classification changes only through `set_classification`; timeline events come back in UTC order.
  - _Requirements: 1.3, 1.5, 1.6, 2.1–2.7, 13.1_

- [x] 9. BTS ingestion
  - [x] 9.1 Download steps in `docs/data.md` for Jan and Feb 2023.
  - [x] 9.2 `ingest/timezones.py` (airportsdata lookup, `2400`, midnight crossing; keep original local value and zone) with unit tests.
  - [x] 9.3 `ingest/bts.py` to write per-day Parquet plus `manifest.json` with hashes; data-quality report.
  - [x] 9.4 Property test: every normalized timestamp is timezone-aware UTC.
  - [x] 9.5 Run `scripts/check_test_selection.py` for the schema hook expression and confirm it collects tests.
  - _Requirements: 3.1–3.6, 13.1_

- [x] 10. Calibration
  - `calibrate.py` using calibration days only: departure-rate throughput proxy (selected percentile plus the declared sensitivity percentiles, as an integer rate per hour with a documented interpolation and rounding rule) and turnaround per carrier with bounds. Write into the config's `calibrated` block, labelled `inferred`.
  - _Requirements: 7.2, 7.7, 7.9_

- [x] 11. **Freeze checkpoint**
  - Review the calibration days and every candidate control day (weather and disruption check); record a retained / flagged / excluded decision with a reason for each. Select the ground-stop timestamps with rationale. Set the recovery threshold and minimum |D|. Freeze, run the baseline and sensitivity variants, and commit config and frozen record together **before opening any validation output**.
  - _Requirements: 1.3, 1.7, 7.3, 7.4, 7.10, 8.7_

- [x] 12. Validation
  - [x] 12.1 M, D, E, R per airport-hour exactly as in design §8.1: scheduled-hour bucketing, local-hour alignment, the shared `Op` set, per-day normalization before the control mean, pooled aggregates, null for undefined. Tests: a hand-computed fixture where the mean of ratios differs from the ratio of sums; a cancelled flight that changes only the denominator; a control day with `N_sched = 0`; a pooled aggregate that differs from the mean of airport-hour ratios; `M_norm = M_raw / N_sched`.
  - [x] 12.1a Cohort counts and numerator eligibility per design §8.1 (scheduled, cancelled, operated, diverted, missing, eligible; identities tested; counts returned with every metric; cancelled flights never imputed; diverted flights excluded from both numerators and kept in the denominator).
  - [x] 12.2 Summary metrics per design §8.2, with and without `position_unknown` flights.
  - [x] 12.3 Observed delay-cause diagnostic and the separate modelled-components panel data (design §8.3), with not-attributed categories. No numerical comparison between them.
  - [x] 12.4 Immutable ValidationRecord storage; sensitivity variants reported next to the baseline.
  - _Requirements: 6.14, 8.1–8.9, 8.5a, 8.5b, 9.1–9.5_

## Phase 3 — Interface and release

- [x] 13. API
  - [x] 13.1 Endpoints in design §9 with labelled numeric fields.
  - [x] 13.2 Integration test on the hand-built fixture.
  - [x] 13.3 PostgreSQL triggers that reject UPDATE and DELETE on Scenario, RunRecord, ModelParameter and ValidationRecord, with a test that raw SQL edits fail.
  - _Requirements: 10.1, 12.1–12.3_

- [x] 14. Frontend
  - [x] 14.1 App shell, theme tokens, and the label colour system.
  - [x] 14.2 Incident Overview view.
  - [x] 14.3 Evidence and Timeline view, showing ground-stop candidates with their wording and precision.
  - [x] 14.4 Dependency Network view with airport → flight → tail drill-down, the edge inspector, and `position_unknown` flags.
  - [x] 14.5 Simulation and Validation view: controls to re-run each frozen scenario (ground stop and no-ground-stop baseline) from its stored record and verify byte-identical output, run records, airport states over time, M/D series with control band, total excess departure delay minutes and excess departure delay minutes per scheduled departure, with the six cohort counts beside each, sensitivity variants, control-day decisions, the observed delay-cause diagnostic and separate modelled components, cohort counts, and the limitations panel.
  - _Requirements: 10.1–10.3, 11.1–11.7_
  - _Note: launching new or modified scenarios is deferred to Butterfly Lab (post-v0.1)._

- [x] 15. Documentation and release check
  - [x] 15.1 `docs/methodology.md` (attribution, R vs E, validation, freezing, sensitivity) and `docs/limitations.md` (including the throughput-proxy bias and `position_unknown` handling).
  - [x] 15.2 Run the `full` test suite (`HYPOTHESIS_PROFILE=full`) and `scripts/check_test_selection.py` from a clean clone; confirm the app loads the preloaded investigation with no login.
  - [x] 15.3 Record what worked and what failed with Kiro during v0.1 for the write-up.
  - _Requirements: 11.7, 14.1, 14.2_
