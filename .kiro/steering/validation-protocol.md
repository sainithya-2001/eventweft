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
- Control days: matched Wednesdays (default Jan 4, Jan 18, Jan 25, Feb 1, 2023), aligned by local clock hour at each airport.
- Calibration uses only the configured calibration days. Never use Jan 10 to 12, 2023, control days, or any Jan 11 outcome to set parameters.
- The replay config is frozen before validation results are inspected. Do not edit `data/config/aviation_2023_replay.yaml` after freezing. If a change is genuinely needed, stop and ask the user; the change requires `data/frozen/OVERRIDE.md` with the reason and date, and the result must be reported as post-freeze.
- Report results as airport-hour and network aggregates, never as flight-by-flight causal claims.
- Report every delay metric as a total and per scheduled departure (scheduled includes cancelled flights).
- Sensitivity variants (rate percentiles, every ground-stop candidate) are declared in the config before freezing and reported next to the baseline. Variants added after freezing are labelled post-freeze.
- Do not freeze while any source id, selected timestamp, rationale, threshold, or control-day decision is `TODO`.
- Delay-cause comparison is an approximate mechanism check, not causal proof: rotation_wait ↔ LateAircraftDelay, outage_hold + capacity_queue ↔ NASDelay. Align on arrivals: carry modelled components to modelled arrival, count only flights with modelled arrival delay ≥ 15 minutes, aggregate by destination airport and arrival hour. Weather, carrier, and security are `not attributed`.
- Report misses, residuals, and excluded control days with the same prominence as matches.
