# Implementation Plan — EVENTWEFT v0.1

Work one task at a time. Checkpoint A must pass before any real BTS data is used.

## Phase 1 — Prove the engine on data we control

- [ ] 1. Project scaffolding
  - Create the repository structure from design §2: README with run instructions, `.gitignore` (gitignore `data/raw/` and secrets only; never `.kiro/`), an open-source LICENSE, docker-compose (PostgreSQL, API, frontend), backend and frontend skeletons, and pytest with Hypothesis `fast` and `full` profiles.
  - _Requirements: 12.1, 14.1_

- [ ] 2. Replay configuration schema
  - [ ] 2.1 Pydantic model for `aviation_2023_replay.yaml` (design §7), including ground-stop candidates with original wording, precision, and approximation note, sensitivity variants, and control-day decisions.
  - [ ] 2.2 Canonical YAML hashing (SHA-256) and the template/frozen state check.
  - [ ] 2.3 Freeze preconditions: refuse to freeze while any source id, selected value, rationale, threshold, or control-day decision is unset or `TODO`.
  - _Requirements: 1.2–1.4, 1.7, 7.1, 7.10_

- [ ] 3. Generic engine
  - [ ] 3.1 Generic dataclasses: Activity, UnitResource, RateResource, Shock, FixedOutcome, Model, RunResult.
  - [ ] 3.2 `simulate()` in SimPy per design §5.2 and §5.2a: fixed same-instant event order, request priority keys, exact delay decomposition.
  - [ ] 3.3 Removed activities break the chain and flag the next activity `position_unknown` (design §5.2b).
  - [ ] 3.4 Resource states (operational, disrupted, recovering, restored) and modelled recovery time.
  - [ ] 3.5 Engine-isolation test: no module under `engine/` imports `domains`.
  - _Requirements: 5.1–5.3, 6.4, 6.5, 6.7–6.12, 13.3_

- [ ] 4. Synthetic scenario test
  - Two airports, several aircraft, simultaneous ready times, a ground stop ending at the same instant as a slot release, and one removed flight. Hand-compute the expected departure times and delay components, commit them in the test, and make it pass.
  - _Requirements: 6.4, 6.8, 13.4_

- [ ] 5. Engine property tests (Hypothesis, synthetic models)
  - Determinism; no negative delays or components; components sum to the total; an empty shock list gives zero outage hold and M = 0; a removed activity never appears in a chain; no rate resource exceeds its rate in any 60-minute window.
  - _Requirements: 6.9, 6.12, 13.1, 13.2_

- [ ] 6. Aviation adapter on a hand-built fixture
  - [ ] 6.1 Write a 1-day, 3-airport schedule in BTS column format by hand (a few tails, one cancellation, one missing tail number).
  - [ ] 6.2 `adapter.build_model`: flights → activities, tails → unit resources, airports → rate resources; chain breaks and `position_unknown` flags with counts.
  - [ ] 6.3 Emit Entity and Dependency rows; property test that every dependency references existing entities.
  - _Requirements: 4.1–4.6, 6.2–6.4_

- [ ] 7. Runs and reproducibility on the fixture
  - [ ] 7.1 Immutable Scenario, RunRecord (initial conditions + parameters), and ModelParameter storage, with `parent_id` on scenarios.
  - [ ] 7.2 Run the ground-stop and no-ground-stop scenarios on the fixture and compute M.
  - [ ] 7.3 Property tests: a child scenario leaves parent records byte-identical; re-running from a stored run record reproduces identical results; every run record holds the engine version and full parameter set.
  - _Requirements: 6.1, 7.5–7.8, 13.1_

- [ ] **Checkpoint A** — Tasks 1–7 pass with the `full` Hypothesis profile. Record in the Kiro notes what the synthetic test caught.

## Phase 2 — Real data, evidence, and validation

- [ ] 8. Evidence layer
  - [ ] 8.1 Source, Claim, ClaimSource, ClaimAudit, and TimelineEvent models.
  - [ ] 8.2 `evidence/service.py`: reject claims without sources; `set_classification` with audit and the confirmed-upgrade rule.
  - [ ] 8.3 `data/seed/evidence.yaml`: ~10 curated claims, including every ground-stop candidate with original wording and precision; key timeline events.
  - [ ] 8.4 Property tests: every accepted claim has a valid source; classification changes only through `set_classification`; timeline events come back in UTC order.
  - _Requirements: 1.3, 1.5, 1.6, 2.1–2.7, 13.1_

- [ ] 9. BTS ingestion
  - [ ] 9.1 Download steps in `docs/data.md` for Jan and Feb 2023.
  - [ ] 9.2 `ingest/timezones.py` (airportsdata lookup, `2400`, midnight crossing; keep original local value and zone) with unit tests.
  - [ ] 9.3 `ingest/bts.py` to write per-day Parquet plus `manifest.json` with hashes; data-quality report.
  - [ ] 9.4 Property test: every normalized timestamp is timezone-aware UTC.
  - _Requirements: 3.1–3.6, 13.1_

- [ ] 10. Calibration
  - `calibrate.py` using calibration days only: departure-rate throughput proxy (selected percentile plus the declared sensitivity percentiles) and turnaround per carrier with bounds. Write into the config's `calibrated` block, labelled `inferred`.
  - _Requirements: 7.2, 7.7, 7.9_

- [ ] 11. **Freeze checkpoint**
  - Review the calibration days and every candidate control day (weather and disruption check); record a retained / flagged / excluded decision with a reason for each. Select the ground-stop timestamps with rationale. Set the recovery threshold and minimum |D|. Freeze, run the baseline and sensitivity variants, and commit config and frozen record together **before opening any validation output**.
  - _Requirements: 1.3, 1.7, 7.3, 7.4, 7.10, 8.7_

- [ ] 12. Validation
  - [ ] 12.1 M, D, E, R per airport-hour with local-hour alignment for controls and the control band; totals and per-scheduled-departure versions.
  - [ ] 12.2 Summary metrics: total excess, peak hour, recovery time, late-aircraft contribution; with and without `position_unknown` flights.
  - [ ] 12.3 Arrival-side cause comparison (design §8) and not-attributed categories.
  - [ ] 12.4 Immutable ValidationRecord storage; sensitivity variants reported next to the baseline.
  - _Requirements: 6.4, 8.1–8.9, 9.1–9.3_

## Phase 3 — Interface and release

- [ ] 13. API
  - [ ] 13.1 Endpoints in design §9 with labelled numeric fields.
  - [ ] 13.2 Integration test on the hand-built fixture.
  - _Requirements: 10.1, 12.1–12.3_

- [ ] 14. Frontend
  - [ ] 14.1 App shell, theme tokens, and the label colour system.
  - [ ] 14.2 Incident Overview view.
  - [ ] 14.3 Evidence and Timeline view, showing ground-stop candidates with their wording and precision.
  - [ ] 14.4 Dependency Network view with airport → flight → tail drill-down, the edge inspector, and `position_unknown` flags.
  - [ ] 14.5 Simulation and Validation view: run controls for each scenario, run records, airport states over time, M/D series with control band, total and per-departure metrics, sensitivity variants, control-day decisions, the mechanism comparison, and the limitations panel.
  - _Requirements: 10.1–10.3, 11.1–11.7_

- [ ] 15. Documentation and release check
  - [ ] 15.1 `docs/methodology.md` (attribution, R vs E, validation, freezing, sensitivity) and `docs/limitations.md` (including the throughput-proxy bias and `position_unknown` handling).
  - [ ] 15.2 Run the `full` test suite from a clean clone; confirm the app loads the preloaded investigation with no login.
  - [ ] 15.3 Record what worked and what failed with Kiro during v0.1 for the write-up.
  - _Requirements: 11.7, 14.1, 14.2_
