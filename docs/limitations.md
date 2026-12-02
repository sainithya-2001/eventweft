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
  time, so the adapter cannot place it. It is kept in `data/normalized/2023-01-05.excluded.parquet` and counted in
  `data_quality.json`. Because it is absent from the model input, the next flight on that tail (3410, PSP to SFO) links
  to the earlier flight 3402 from OAK to PSP as a valid rotation. With the cancelled flight present, that flight would
  have been position unknown after a removed flight. 2023-01-05 is a calibration day.