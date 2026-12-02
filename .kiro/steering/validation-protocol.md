---
inclusion: fileMatch
fileMatchPattern: ["data/config/**", "data/frozen/**", "backend/eventweft/validation/**", "backend/eventweft/domains/aviation/calibrate.py"]
---

# Validation protocol (2023 backtest)

- Attribution is a difference of differences:
  - M = S_outage − S_no_outage (same initial state and parameters; only the shock differs)
  - D = A_jan11 − mean(A_control), with the control min/max shown as a band
  - E = M − D (signed model error)
  - R = D − M (observed excess not reproduced). Never call R "unexplained" by default: it may reflect model limits, missing data, other operational factors, or the control baseline.
- Control days: matched Wednesdays (default candidates Jan 4, Jan 18, Jan 25, Feb 1, Feb 8, Feb 15, 2023), aligned by local clock hour at each airport.
- Calibration uses only the configured calibration days. Never use Jan 10 to 12, 2023, control days, or any Jan 11 outcome to set parameters.
- The replay config is frozen before validation results are inspected. Do not edit `data/config/aviation_2023_replay.yaml` after freezing. If a change is genuinely needed, stop and ask the user; the change requires `data/frozen/OVERRIDE.md` with the reason and date, and the result must be reported as post-freeze.
- Report results as airport-hour and network aggregates, never as flight-by-flight causal claims.
- Report two metrics, named exactly `total excess departure delay minutes` and `excess departure delay minutes per scheduled departure` (a system-level delay-burden metric, not the average delay among operated flights; add no eligible-only metric without documenting it first). Show the six cohort counts beside every value, using the exact formulas in design §8.1: bucket by scheduled departure, normalize each control day by its own scheduled departure count (cancelled flights included) before taking the control mean, pool aggregates within each day, and use the same flight set on the observed and modelled sides. Undefined values are null, never 0.
- Sensitivity variants (rate percentiles, every ground-stop candidate) are declared in the config before freezing and reported next to the baseline. Variants added after freezing are labelled post-freeze.
- Do not freeze while any source id, selected timestamp, rationale, threshold, or control-day decision is `TODO`.
- Primary validation compares simulated departure delay with observed departure delay. Never treat departure and arrival delay as interchangeable, and never use modelled arrival in a validation metric.
- BTS cause codes (arrival side) are an observed diagnostic only. Show them apart from the modelled components (`pre_t0_backlog`, `rotation_wait`, `outage_hold`, `capacity_queue`). Compute no difference, ratio, or error between the two. Late-aircraft numerical attribution is deferred until a method is defined and reviewed. Weather, carrier, and security are `not attributed`.
- Cohorts (design §8.1): report scheduled, cancelled, operated, diverted, missing, and eligible counts. Only eligible flights enter delay numerators, raw and normalized, observed and modelled. Never assign a delay to a cancelled flight. Diverted flights are removed from both runs, excluded from both numerators, and kept in the scheduled denominator.
- Report misses, residuals, and excluded control days with the same prominence as matches.
