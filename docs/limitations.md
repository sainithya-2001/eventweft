# Limitations

Known limits of EVENTWEFT v0.1 that affect how results should be read. The method itself is in `docs/methodology.md`.
Numbers cite the committed file they come from.

## Data

- **Airport time zone override (PBI).** BTS reports flights at Palm Beach International (PBI), but the `airportsdata`
  package does not list that code. Ingestion applies a documented override, **PBI → `America/New_York`** (source:
  FAA/IATA airport location, West Palm Beach, Florida), used only for a code with no `airportsdata` entry. Over the eleven
  days this affects 1,746 rows (874 flights leaving PBI and 872 arriving). The data-quality report counts them under
  "zone override applied". They are not exclusions. The zone is Eastern Standard Time on the days used, and the
  override table is in `backend/eventweft/ingest/timezones.py`. The same entry gives PBI's location (26.6832, −80.0956;
  source: FAA airport data), used only to place it on the network view; no model value depends on it. See `docs/data.md`.
- **One row excluded.** One row (2023-01-05, a cancelled OO flight 3402, SFO to PSP, tail N408SY) has no scheduled elapsed
  time, so the adapter cannot place it as a flight. It is kept in `data/normalized/2023-01-05.excluded.parquet` and
  counted in `data_quality.json`. It still breaks its tail's chain: the adapter takes it as a marker, so the next flight
  on that tail (3410, PSP to SFO) is position unknown with the reason `excluded_row` instead of linking to the earlier
  flight 3402 from OAK to PSP. The marker is not a flight, so it takes no departure slot, and the model cannot say when
  that aircraft was actually unavailable. 2023-01-05 is a calibration day.
- **Excluded rows break a chain with a reason, not a time.** A flight after an excluded row is assumed available at its
  scheduled departure (the assumption used for every unknown position). An excluded row that has a tail but no scheduled
  departure cannot be placed, so every flight on that tail that day is position unknown. None occurs in the eleven days.

## Validation window

- **Excess delay before 12:00Z is outside the modelled window.** The summary window is 2023-01-11T12:00Z to
  2023-01-12T04:00Z. The ground stop is modelled from 12:15Z, so the overnight NOTAM failure and any delay it caused
  before 12:00Z are not simulated. Observed excess delay in that period is reported as residual and is not part of the
  comparison between M and D.
- **Few control days.** At most four control days remain after the two exclusions, so the thresholds taken from their
  spread rest on four observations per hour and are rough.

## Calibration

- **Departure rates are a throughput proxy, not capacity.** The rate for an airport is the p95 of its actual departures per
  UTC hour on the calibration days (January 3, 5, 6 and 9): linear interpolation, rounded half up, floored at 1. Hours with
  no departures are left out, and rows from different calibration days in the same hour are added together. Declared
  sensitivity variants use p90 and p99, and a fourth, `peak`, uses the largest hourly count seen on those days. Normal-day
  hourly departures are limited by demand, not by the airport, so the proxy probably underestimates the surge rate after a
  ground stop and the model probably overestimates recovery time.
- **Even spacing delays flights that left on time.** The engine grants departures at an even spacing of 3,600 / rate
  seconds. Scheduled departures cluster: on 2023-01-09, 8,697 of 18,233 flights share a scheduled minute with another
  flight at their airport. So the no-outage run queues flights that, in the data, left without delay. An in-sample check
  runs the no-outage model on 2023-01-09 with parameters calibrated from the calibration days only (it starts at the day's
  first scheduled departure; 18,071 flights are compared; this is a check of the parameters, not a validation result):

  | Rates | Simulated total delay, share of observed | Flights delayed, simulated (observed 30%) | Flights with `capacity_queue` > 0 | Per-airport correlation of total delay |
  |---|---|---|---|---|
  | p90 | 184% | 85% | 74% | 0.83 |
  | **p95 (selected)** | **114%** | **79%** | **69%** | **0.87** |
  | p99 | 74% | 74% | 63% | 0.87 |
  | peak | 63% | 71% | 60% | 0.87 |

  Observed total departure delay on that day is 169,014 minutes. Whatever the rate, the baseline delays most flights a
  little, and the rate decides how large the total is. At the peak variant the simulated total is 63% of observed with 71%
  of flights delayed against 30% observed. M is a difference between two runs, so delay the baseline adds in both runs
  cancels in part, but it is not the same as the observed delay it is compared with.
- **Two airports have an assumed rate: ADK and PGV.** Each has one scheduled flight on 2023-01-11 and no departure on any
  calibration day. Each gets the floor rate of 1 per hour, classified `assumed` (not `inferred`). They are listed by code in
  `calibrated.assumed_departure_rate_airports` in the replay config.
- **Turnaround reflects scheduled ground time.** The minimum turnaround per carrier is the p10 of observed gaps between a
  same-tail aircraft's actual arrival and its next actual departure. Those gaps are mostly set by the schedule, so an
  aircraft that arrives late may turn faster than the p10 value. The model holds every aircraft to the full value, so
  `rotation_wait` is likely overstated.

## Model

Results are from the baseline variant with every eligible flight included, for `total excess departure delay minutes`,
unless stated otherwise.

- **The throughput proxy and recovery.** Departure rates are ordinary-day throughput (see Calibration). Normal-day hourly
  departures are limited by demand, not by the airport, so observed throughput understates what an airport can clear
  after a ground stop. The expected effect is that the model drains its queues too slowly and recovers later than the
  airports did. The committed results do not show that effect within the summary window, and they should not be read as
  confirming it. No series recovers within the window, observed or modelled (`baseline/window_totals.json`,
  `recovery_hour_utc`: "not recovered within summary window" for D and M, raw and per departure). Modelled excess is
  below observed excess in every window hour (`baseline/hourly_network.csv`; see the under-prediction entry below). The
  lower p90 rates give more modelled excess, which brings M closer to D rather than further above it
  (`rate_p90/window_totals.json`: M 689,623 minutes against 620,697 at p95). Within the window, whatever pulls M below D
  outweighs the proxy bias, if that bias is present.
- **Position-unknown flights.** A flight whose aircraft cannot be traced to its origin (after a removed flight, a
  schedule overlap, an origin mismatch or an excluded row) has position status `unknown`. It is simulated as if its
  aircraft were available at its scheduled departure, an assumption named in the config
  (`model_rules.position_unknown_assumption`). That assumption gives such a flight no `rotation_wait`, so it may understate
  delay passed down a rotation. On the incident day, 903 eligible flights in the window are position unknown
  (`baseline/window_totals.json`, `removed_by_position_variant`). The `excluded` treatment removes them from every
  delay numerator. The six cohort counts do not change: the removed flights stay counted as eligible, and the number
  removed is reported beside the counts, so the table alone does not show the smaller numerator. Excluding them lowers D
  from 771,688 to 717,024 minutes and M from 620,697 to 613,539, and the percentage error moves from −19.6% to −14.4%.
- **No crews, gates or passenger connections.** The model knows aircraft rotations and airport departure slots only.
  Crew duty limits and crew connections, gate and stand availability, and passengers or bags waiting for connections are
  not modelled. Delay that spread through any of them is not in M.
- **No cancellation decisions.** Cancellations are taken from BTS as fixed inputs and removed from both runs
  (`model_rules.cancellations`). The model never decides to cancel a flight. On the incident day, 1,152 of 15,651
  scheduled departures in the window were cancelled, against 14 to 464 on the control days
  (`baseline/window_totals.json`, `counts`). Their aircraft and slots are freed in both runs.
  Their delay is never counted, and the model cannot show how a different cancellation policy would have changed the day.
- **The pre-T0 overnight backlog is outside the modelled window.** The run starts at T0 = 12:15Z with the aircraft
  positions and departed flights observed up to then. The overnight NOTAM failure is not simulated. Excess delay at
  flights scheduled before 12:00Z is kept in the hourly series but is outside every total (`in_window` false in
  `baseline/hourly_network.csv`). Observed excess in those hours sums to 109,374 minutes, of which 21,270 is at 10Z and
  87,439 at 11Z. Flights scheduled at 11Z that had not left by T0 were held by the modelled stop too, so M at 11Z is
  48,048 minutes, also outside the totals. A flight still waiting at T0 carries its earlier delay as `pre_t0_backlog`,
  equal in both runs, so it cancels in M (design §5.2c).
- **Systematic under-prediction after 15Z.** M is below D in every one of the 16 window hours (`raw_min_R` above 0 in
  every in-window row of `baseline/hourly_network.csv`). The gap grows after the stop is lifted. Over 12Z–15Z the model
  reproduces 90% of D (223,378 of 248,524 minutes), and over 15Z–04Z 76% (397,320 of 523,164). From 15Z on, the hourly
  share is between 58% and 88%, lowest from 00Z to 02Z. The committed results do not say why. Candidates include the
  mechanisms above that the model leaves out (crews, gates, connections, cancellation decisions) and the control
  baseline. None of them has been tested.
- **Over-prediction at some Delta Air Lines hubs: an untested hypothesis.** Five of the 30 reporting airports have M above
  D over the window: DTW (+82%), JFK (+40%), MSP (+20%), BOS (+16%) and ATL (+14%)
  (`baseline/airports_window.csv`, `raw_min_percentage_error`). The other 25 are under-predicted. All five are hubs or
  large stations of Delta Air Lines, but that grouping is outside knowledge and is not in the dataset. The pattern is
  not uniform: other Delta hubs are not over-predicted. At SLC, M is 5,726 minutes against D of 5,748. LGA is at −14%
  and LAX at −30%. At SEA, M is 3,793 against 4,855 (SLC and SEA have no percentage error, because |D| is below the
  8,000-minute minimum). One possible mechanism: DL has the longest minimum turnaround in the config, 57 minutes
  (`calibrated.min_turnaround_min`). Turnarounds reflect scheduled ground time, so `rotation_wait` is likely overstated
  (see Calibration), and most for the carrier with the longest value. v0.1 does not split M or D by carrier, so this has
  not been tested. It should be read as a question for a later version, not a finding.
