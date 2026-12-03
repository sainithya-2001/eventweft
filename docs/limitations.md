# Limitations

Known limits of EVENTWEFT v0.1 that affect how results should be read. Task 15.1 completes this page; entries are added
here as they are found.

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
  cancels in part, but it is not the same as the observed delay it is compared with.- **Two airports have an assumed rate: ADK and PGV.** Each has one scheduled flight on 2023-01-11 and no departure on any
  calibration day. Each gets the floor rate of 1 per hour, classified `assumed` (not `inferred`). They are listed by code in
  `calibrated.assumed_departure_rate_airports` in the replay config.
- **Turnaround reflects scheduled ground time.** The minimum turnaround per carrier is the p10 of observed gaps between a
  same-tail aircraft's actual arrival and its next actual departure. Those gaps are mostly set by the schedule, so an
  aircraft that arrives late may turn faster than the p10 value. The model holds every aircraft to the full value, so
  `rotation_wait` is likely overstated.
