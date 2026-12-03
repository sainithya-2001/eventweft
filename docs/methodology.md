# Methodology

How EVENTWEFT v0.1 attributes departure delay to the ground stop of January 11, 2023, and how that attribution is
checked. The rules come from the implementation spec (`.kiro/specs/eventweft-v0-1/design.md`, cited as "design §n") and
the steering files in `.kiro/steering/`. Every number here is taken from one of these committed files, cited where it is
used:

- `data/config/aviation_2023_replay.yaml` (the replay config, "config")
- `data/frozen/baseline_2023.json` (the frozen record)
- `results/validation_2023/<variant>/window_totals.json`, `hourly_network.csv`, `airports_window.csv` (the validation
  bundle) and `results/validation_2023/manifest.json`
- `frontend/public/snapshot/manifest.json` (the static snapshot)

Unless a passage says otherwise, a result is the baseline variant with every eligible flight included (the
position-unknown treatment `included`), for the metric `total excess departure delay minutes`. Limits that affect how
the results should be read are in `docs/limitations.md`.

## 1. Question and scope

**What v0.1 answers.** How much excess departure delay on January 11, 2023 can be attributed to the nationwide ground
stop, as reproduced by a simulation of the US domestic network, and how close that is to the excess observed in the
BTS on-time records. The comparison runs over a fixed summary window, 2023-01-11T12:00Z to 2023-01-12T04:00Z
(16 whole UTC hours; `validation.summary_window_utc` in the config). The ground stop is modelled from 12:15Z to 14:07Z,
the S1 reading of the FAA testimony (`ground_stop.selected` in the config; classification `assumed`, because S1 is the
only source that gives both the order and the lift time).

Two metrics are reported side by side, named exactly as in the config (`validation.raw_metric`,
`validation.normalized_metric`):
- `total excess departure delay minutes`;
- `excess departure delay minutes per scheduled departure`, a system-level delay burden whose denominator is every
  scheduled departure, cancelled and diverted flights included. It is not the average delay among operated flights,
  and v0.1 defines no eligible-only metric (design §8.1).

Results are network and airport-hour aggregates. The headline: the model attributes 620,697 minutes of excess
departure delay to the ground stop over the window (M) against 771,688 minutes observed (D), so it reproduces 80% of the
observed excess. 150,991 minutes are not reproduced (R), and the percentage error is −19.6%
(`baseline/window_totals.json`, `position_unknown_included.network_window_totals`).

**What v0.1 does not answer.**
- It makes no flight-by-flight causal claim. A flight's simulated delay is a model output, not a finding about that
  flight.
- It does not model what happened before 12:15Z (the overnight NOTAM failure), cancellations, crews, gates or passenger
  connections, or arrival delay. Arrival-side BTS cause codes are shown only as a separate observed diagnostic (§5).
- It does not predict disruptions, rank airports by agreement, or say why the unreproduced excess (R) exists. R may
  reflect model limits, missing data, other operational factors or the control baseline (`validation-protocol.md`).

## 2. Observed side

**Data.** BTS on-time performance records for the incident day, the six candidate control days and the four
calibration days, ingested into `data/normalized/` with a SHA-256 per file (`docs/data.md`).

**Cohorts.** Every flight is bucketed by its scheduled departure, at its origin airport and local clock hour, and counted
in six cohorts (design §8.1; `validation.cohort_counts_displayed_with_metrics` in the config):

| Cohort | Definition |
|---|---|
| scheduled | every scheduled departure in the bucket |
| cancelled | `Cancelled = 1` |
| operated | scheduled minus cancelled (diverted flights included) |
| diverted | operated with `Diverted = 1` |
| missing | operated, not diverted, but lacking a model field or a valid `DepDelayMinutes` |
| eligible | operated, not diverted, with every field and a valid `DepDelayMinutes` |

`scheduled = cancelled + operated` and `operated = diverted + missing + eligible` hold for every airport-hour. Only
eligible flights enter a delay numerator, observed or modelled. Cancelled, diverted and missing flights stay in the
per-departure denominator. Over the summary window (`baseline/window_totals.json`, `counts`):

| Day | scheduled | cancelled | operated | diverted | missing | eligible |
|---|---|---|---|---|---|---|
| 2023-01-11 (incident) | 15,651 | 1,152 | 14,499 | 41 | 0 | 14,458 |
| 2023-01-18 | 15,683 | 407 | 15,276 | 30 | 0 | 15,246 |
| 2023-01-25 | 15,719 | 464 | 15,255 | 20 | 0 | 15,235 |
| 2023-02-08 | 15,733 | 14 | 15,719 | 26 | 0 | 15,693 |
| 2023-02-15 | 16,045 | 283 | 15,762 | 32 | 0 | 15,730 |

**Control days.** The candidates are the six Wednesdays around the incident (`days.controls` in the config). Each has a
recorded decision, reason and source (`days.control_day_decisions`). Days decided `retained` or `flagged` form the
control set. `excluded` days are not read.

| Day | Decision | Reason (abridged from the config) |
|---|---|---|
| 2023-01-04 | excluded | Bay Area storm during post-holiday recovery; BTS mean departure delay 28.6 min |
| 2023-01-18 | retained | no major disruption found; cancellations 2.5%, mean departure delay 9.0 min |
| 2023-01-25 | flagged | cross-country snow system; cancellations 2.9%, mean departure delay 14.6 min |
| 2023-02-01 | excluded | ice storm from Texas to West Virginia; BTS: 12.3% of scheduled flights cancelled |
| 2023-02-08 | retained | no major disruption found; cancellations 0.1%, mean departure delay 6.6 min |
| 2023-02-15 | retained | no major disruption found; cancellations 1.7%, mean departure delay 12.9 min |

Four control days remain: January 18 and 25 and February 8 and 15. Controls are aligned with the incident day by local
clock hour at each airport (`validation.control_alignment`).

**D, the observed excess.** For airport `a` and local hour `k`, with `X_obs` the summed departure delay of eligible
flights (negative delays clipped to 0; design §8.1):

- raw: `D(a, k) = A_jan11(a, k) − mean over controls of A_c(a, k)`, where `A = X_obs`;
- per scheduled departure: each day is divided by its own scheduled departures first, `r = X_obs / N_sched`, and
  `D = r_jan11 − mean over controls of r_c`, the mean of per-day ratios (not a ratio of sums).

The control band is the minimum to maximum of the control values. Network and window aggregates add raw values, and
pool per-departure values within each day before averaging (design §8.1). Over the window the observed incident-day
total is 943,826 minutes, the control mean 172,138, and D 771,688. Per scheduled departure: 60.30 minutes observed,
10.89 control mean, D 49.42 (`baseline/window_totals.json`).

## 3. Model side

**Generic engine** (design §5; the engine imports nothing from the aviation domain):

| Concept | Meaning | Aviation mapping |
|---|---|---|
| Activity | work with a scheduled start, a duration and required resources | a flight; start = scheduled departure, duration = scheduled block time |
| UnitResource | used by one activity at a time, with a minimum gap between uses | an aircraft (tail number); gap = minimum turnaround |
| RateResource | grants starts at a limited rate | an airport's departures; rate = departures per hour |
| Shock | a rate resource is unavailable over a half-open window `[start, end)` | the ground stop at every airport |
| FixedOutcome | an activity whose outcome is given, not simulated | flights that departed before T0; cancelled and diverted flights (removed from both runs) |

Times are integer seconds on the UTC axis. A rate resource with rate `r` grants at most one start every
`ceil(3600 / r)` seconds. Each run starts at T0 = 12:15Z, the selected ground-stop start (`t0_utc` in
`baseline/window_totals.json`).

**Fixed event order and grant key.** At each instant one coordinator processes five phases in a fixed order:
`shock_end`, `shock_start`, `release`, `request`, `grant` (`model_rules.same_instant_event_order` in the config). Events
sort by `(time, phase, phase_key, kind, entity_id, ordinal)` (`model_rules.event_sort_key`). Each rate resource grants
its lowest queued request by `(ready_time, scheduled_departure, flight_id)` (`model_rules.queue_priority`; design
§5.2a). No outcome depends on SimPy's tie-breaking, process creation order or hash order. A shock that ends at `t`
allows a grant at `t`, and one that starts at `t` blocks it. No burst credit builds up during a shock.

**Delay components.** Each simulated flight's delay, `sim_start − scheduled_start`, splits into four consecutive,
mutually exclusive intervals that sum exactly in integer seconds (design §5.2c):

| Part | Meaning |
|---|---|
| `pre_t0_backlog` | delay accrued before T0 for a flight not yet departed at T0; a diagnostic, equal in both runs |
| `rotation_wait` | waiting for the aircraft: its previous flight's simulated arrival plus the minimum turnaround |
| `outage_hold` | ready to depart, inside a ground-stop window |
| `capacity_queue` | ready to depart, outside the ground stop, waiting for a departure slot |

**Position unknown.** A rotation link from flight `p` to the next flight `f` on the same tail is valid only if `p`
operates in the run and `p`'s destination is `f`'s origin. After a removed flight, a schedule overlap, an origin
mismatch or an excluded ingestion row, the chain breaks with a recorded reason and `f` has position status `unknown`.
The model then assumes the aircraft is available at `f`'s scheduled departure
(`model_rules.position_unknown_assumption`). It never moves an aircraft between airports except by a flight. Results
are reported with these flights included in the numerators and with them excluded (§5).

**Airport states.** Each departure resource is sampled every 15 minutes: `operational` (no shock yet), `disrupted`
(a shock is active), `recovering` (the shock has ended and the queue is not empty) and `restored` (the queue has emptied
after the shock; the first such sample is the airport's modelled recovery time). Every sample also records the queue
length (design §5.2b).

**M, the modelled excess.** Two runs share every input and parameter. They differ only in the shock: S_outage applies
the ground stop, S_no_outage applies none. With `X_mod` the summed simulated departure delay of the same eligible
flights as on the observed side:

`M(a, k) = X_mod(a, S_outage, k) − X_mod(a, S_no_outage, k)`

Per scheduled departure, M is divided by the incident day's scheduled departures. Delay the model adds in both runs,
including `pre_t0_backlog`, cancels in M. No modelled arrival enters M, D, E or R (design §8.1).

## 4. Calibration

Parameters come only from the four calibration days, January 3, 5, 6 and 9, 2023 (`days.calibration`). These exclude
January 10 to 12, every control day and late December 2022. No incident-day outcome sets a parameter
(`validation-protocol.md`).

**Departure rates, a throughput proxy.** An airport's rate is the 95th percentile of its actual departures per UTC hour
over the calibration days. Only hours with at least one departure count. Rows from different calibration days in the
same hour are added together, and the percentile uses linear interpolation rounded half up, floored at 1 per hour
(`calibration_rules`, `calibrated.method`). This measures throughput on ordinary days, not capacity. For example, the
selected rates are ATL 71, DFW 68, ORD 66 and DEN 65 departures per hour (`calibrated.departure_rate_per_hour`).
ADK and PGV had no departure on any calibration day. They get the floor rate of 1, classified `assumed`
(`calibrated.assumed_departure_rate_airports`). Every other rate is `inferred`.

**Declared rate variants.** Before freezing, the config declared three more rate tables, run and reported next to the
baseline: p90, p99 and `peak` (the largest single-hour count on the calibration days)
(`sensitivity_variants.departure_rate_percentiles`, `departure_rate_peak`;
`calibrated.departure_rate_per_hour_sensitivity`). For ATL these are 60, 79 and 82 departures per hour.

**Turnarounds by carrier.** The minimum turnaround is the 10th percentile of the gap from a tail's actual arrival to its
next actual departure, per carrier, rounded to whole minutes and bounded to 15–90 minutes (`calibration_rules`). The
values in `calibrated.min_turnaround_min`, in minutes:

| 9E | AA | AS | B6 | DL | F9 | G4 | HA | MQ | NK | OH | OO | UA | WN | YX |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 42 | 46 | 48 | 45 | 57 | 46 | 42 | 28 | 29 | 48 | 31 | 32 | 54 | 38 | 36 |

## 5. Validation

**Errors.** Computed separately for raw and per-departure values (design §8.1):
- `E = M − D`, the signed model error;
- `R = D − M`, the observed excess the model does not reproduce. R is never called "unexplained" by default;
- percentage error `E / D`, only where |D| is above a minimum fixed before freezing: 8,000 minutes raw and 8.0 minutes
  per departure (`validation.min_abs_D_raw_for_percentage_error`, `min_abs_D_norm_for_percentage_error`). Below it the
  percentage error is undefined (null), never 0.

**Peak and recovery hours** (design §8.2). The peak hour is the window hour with the largest network D, or M for the
modelled peak. The recovery hour is the first hour `h0` at or after the hour containing T0 with both `h0` and `h0 + 1`
below a threshold, both inside the window. The thresholds are 4,000 minutes per hour raw and 4.0 minutes per departure
(`validation.recovery_threshold_raw_min_per_hour`, `recovery_threshold_norm_min_per_departure`). They and the minimum
|D| above come from the control-day spread: the median hourly standard deviation across the four accepted controls was
4,060 minutes raw and 4.01 per departure, and the minimum |D| is twice that, rounded (config comment on those keys).

**Baseline results over the window** (`baseline/window_totals.json`):

| Quantity | Raw, all flights | Raw, position unknown excluded | Per departure, all flights | Per departure, excluded |
|---|---|---|---|---|
| D (attributed, data) | 771,688 | 717,024 | 49.42 | 45.91 |
| M (attributed, model) | 620,697 | 613,539 | 39.66 | 39.20 |
| E = M − D (residual) | −150,991 | −103,485 | −9.76 | −6.71 |
| R = D − M (residual) | 150,991 | 103,485 | 9.76 | 6.71 |
| Percentage error (residual) | −19.6% | −14.4% | −19.7% | −14.6% |

- Peak hour: 12:00Z for observed D, raw and per departure. For modelled M it is 13:00Z raw and 12:00Z per departure
  (`peak_hour_utc`).
- Recovery hour: not recovered within summary window, for D and M, raw and per departure, in both treatments
  (`recovery_hour_utc`).
- By hour, M is below D in every one of the 16 window hours (`baseline/hourly_network.csv`, column `raw_min_R`). Over
  12Z–15Z the model reproduces 90% of D (223,378 of 248,524 minutes). Over 15Z–04Z it reproduces 76% (397,320 of
  523,164 minutes).

**Position-unknown treatments.** The `excluded` treatment removes flights with position status `unknown` from every delay
numerator, on the incident day and on each control day. Denominators and cohort counts are unchanged, and the number
removed is reported beside them: 903 eligible incident-day flights (`removed_by_position_variant`).

**Observed delay causes and modelled components: an approximate mechanism comparison, not causal proof.** BTS cause
codes (`CarrierDelay`, `WeatherDelay`, `NASDelay`, `SecurityDelay`, `LateAircraftDelay`) describe arrival delay. BTS
fills them only for flights 15 or more minutes late, and they are aggregated by destination airport and actual arrival
hour (`validation.delay_cause_diagnostic`). The modelled components come from departure delay, by origin airport and
scheduled departure hour. The two are shown as two separate panels with different labels and no shared axis. No
difference, ratio or error is computed between them, and numerical late-aircraft attribution is deferred (design §8.3).
Weather, carrier and security minutes are `not attributed`. NAS and late-aircraft minutes are observed indicators only:
NAS covers more than ground stops, and a late-aircraft code does not show where a delay began.

## 6. Freezing and reproducibility

**Freezing.** Before any validation result was opened, the replay config was frozen into `data/frozen/baseline_2023.json`
(design §7). The record holds:
- config hash `954b296d4aa3762a1755e380d4d450d119a17d122097063d1fe46c1783d3f26a`, the SHA-256 of the canonicalized YAML;
- the SHA-256 of every normalized dataset file;
- engine version `0.1.1`;
- git commit `fdc37cad…` (recorded with `git_dirty: true`; the freeze is made before the commit);
- seed `null` (the engine has no randomness);
- the frozen-at time;
- for each of the six variants, the two run ids, result paths and result SHA-256s. Variants sharing a rate table share a
  no-outage run, so the record names 10 distinct runs.

A test fails if the config's hash ever differs from the record, unless `data/frozen/OVERRIDE.md` gives a reason and a
date and the results are reported as post-freeze. No override exists.

**Determinism.** Identical inputs give byte-identical outputs. Model inputs are sorted into a canonical order, results
are serialized sorted by activity id, and every run re-runs byte for byte from its stored record before the record is
written (design §5.2, §7).

**Rebuilding the backtest.** `data/frozen/runs/` and `data/validation/` are not committed. `python -m
eventweft.runs.regenerate` rebuilds them from the frozen record under the recorded run, scenario and validation-record
ids. It exits non-zero unless every run result matches the record's SHA-256, and unless every validation results file
matches `results/validation_2023/manifest.json` and the bundle exported from the rebuilt records equals the committed
bundle byte for byte. It never writes the config or the frozen record. The rebuild has been verified hash-identical on a
fresh Linux clone and on Windows (`README.md`, "Reproduce the backtest").

**Static snapshot.** The public demo serves the API responses stored in `frontend/public/snapshot/`, exported by
`scripts/export_static_snapshot.py`. Its manifest lists the SHA-256 and size of every stored file (8,221 gzip-compressed
JSON files) and the frozen config hash (`frozen_config_sha256`), and a frontend test checks every file against it.

## 7. Sensitivity

Six variants were declared in the config before freezing and run with the same rules. They are listed in a fixed order,
baseline first and the rest by name (`results/validation_2023/manifest.json`), never ranked by agreement. Values are over
the summary window, from each variant's `window_totals.json`:

| Variant | Rates | Ground stop | M, raw (all flights) | % error, raw, all flights | % error, raw, excluded | % error, per departure, all flights |
|---|---|---|---|---|---|---|
| `baseline` | p95 | S1, 12:15Z–14:07Z | 620,697 | −19.6% | −14.4% | −19.7% |
| `ground_stop_S2` | p95 | S2, 12:15Z–13:50Z | 485,118 | −37.1% | −33.0% | −37.3% |
| `rate_p90` | p90 | S1 | 689,623 | −10.6% | −5.2% | −10.8% |
| `rate_p99` | p99 | S1 | 565,787 | −26.7% | −21.8% | −26.8% |
| `rate_peak` | peak | S1 | 543,865 | −29.5% | −24.8% | −29.7% |
| `staggered_ewr_atl` | p95 | S1, with ATL and EWR released at 13:15Z | 579,328 | −24.9% | −20.0% | −25.1% |

D is the same in every variant (771,688 minutes raw), because only the model side changes. Every variant
under-predicts. The S2 window, which ends 17 minutes earlier, under-predicts most. Lower rates (p90) give more modelled
excess and a smaller error.

**Why the baseline was not switched.** `rate_p90` has the smallest error, but the baseline stays p95 with the S1 window.
Both were chosen and frozen before any validation result was opened (§6). The variants were declared to show how much
the result depends on those choices, not to pick the best fit. Choosing the rate table that best matches January 11
would set a parameter from the incident-day outcome, which the validation protocol forbids, and would turn the
backtest into a fit. A variant chosen after seeing results would have to be reported as post-freeze.

## 8. Label system

Every number shown in the API and the interface carries one of six labels (`backend/eventweft/api/labels.py`;
design §9; `product.md`):

| Label | Shown as | May be applied to |
|---|---|---|
| `observed` | observed | BTS values and counts: delays, the six cohort counts, control-day values, the control mean and band |
| `modelled` | modelled | simulation outputs and parameters: run totals, calibrated rates, turnarounds, thresholds, queue lengths |
| `attributed_model` | attributed (model) | M, and the modelled delay components (`pre_t0_backlog`, `rotation_wait`, `outage_hold`, `capacity_queue`) |
| `attributed_data` | attributed (data) | D (incident day minus the control mean), and NAS and late-aircraft cause minutes as observed indicators |
| `not_attributed` | not attributed | weather, carrier and security cause minutes |
| `residual` | residual | E, R and the percentage error |

A value that does not exist is null with its label, shown as "undefined", and never 0. Ratios of labelled values are
not given one of the six labels. The interface's "M ÷ D" share (80% for the baseline) has its own derived chip
(`frontend/lib/labels.ts`, `DERIVED_LABELS`). Anything a simulation produces is modelled or hypothetical, never
`confirmed`. That word is reserved for evidence claims with a source (`evidence-integrity.md`).
