# Limitations

Known limits of EVENTWEFT v0.1 that affect how results should be read. Task 15.1 completes this page; entries are added
here as they are found.

## Data

- **Airport time zone override (PBI).** BTS reports flights at Palm Beach International (PBI), but the `airportsdata`
  package does not list that code. Ingestion applies a documented override, **PBI → `America/New_York`** (source:
  FAA/IATA airport location, West Palm Beach, Florida), used only for a code with no `airportsdata` entry. Over the nine
  days this affects 1,436 rows (719 flights leaving PBI and 717 arriving). The data-quality report counts them under
  "zone override applied". They are not exclusions. The zone is Eastern Standard Time on the days used, and the
  override table is in `backend/eventweft/ingest/timezones.py`. See `docs/data.md`.
- **One row excluded.** One row (2023-01-05, a cancelled OO flight 3402, SFO to PSP, tail N408SY) has no scheduled elapsed
  time, so the adapter cannot place it as a flight. It is kept in `data/normalized/2023-01-05.excluded.parquet` and
  counted in `data_quality.json`. It still breaks its tail's chain: the adapter takes it as a marker, so the next flight
  on that tail (3410, PSP to SFO) is position unknown with the reason `excluded_row` instead of linking to the earlier
  flight 3402 from OAK to PSP. The marker is not a flight, so it takes no departure slot, and the model cannot say when
  that aircraft was actually unavailable. 2023-01-05 is a calibration day.
- **Excluded rows break a chain with a reason, not a time.** A flight after an excluded row is assumed available at its
  scheduled departure (the assumption used for every unknown position). An excluded row that has a tail but no scheduled
  departure cannot be placed, so every flight on that tail that day is position unknown. None occurs in the nine days.