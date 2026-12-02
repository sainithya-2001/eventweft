# Data: BTS on-time performance files

EVENTWEFT v0.1 replays the January 11, 2023 FAA NOTAM outage against U.S. flight schedules and outcomes. The
data comes from one public source. The raw files are **not committed** (`data/raw/` is gitignored). You download
two files once, put them under `data/raw/`, and the ingestion step writes the normalized per-day files that are
committed (`data/normalized/`).

## The source

- **Publisher:** U.S. Department of Transportation, Bureau of Transportation Statistics (BTS), TranStats.
- **Table:** *Airline On-Time Performance Data*, **Reporting Carrier On-Time Performance (1987-present)**.
- **Landing page:** <https://www.transtats.bts.gov/> → *Aviation Data Library* → *Airline On-Time Performance Data* →
  *Reporting Carrier On-Time Performance (1987-present)*.
- **What it covers:** scheduled and actual times, delays, cancellations, and diversions for domestic flights of the
  carriers that report to BTS. It does not cover every flight in the country (see "Limits" below).

## The two files to download

You need one file per month: **January 2023** and **February 2023**. January holds eight of the eleven days, and
February holds three (2023-02-01, 2023-02-08 and 2023-02-15, all control days).

The simplest route is BTS's pre-zipped monthly files. Each contains every column of the table for that month.

| Month | File name (as downloaded) | Pre-zipped download address |
|---|---|---|
| January 2023 | `On_Time_Reporting_Carrier_On_Time_Performance_1987_present_2023_1.zip` | `https://www.transtats.bts.gov/PREZIP/On_Time_Reporting_Carrier_On_Time_Performance_1987_present_2023_1.zip` |
| February 2023 | `On_Time_Reporting_Carrier_On_Time_Performance_1987_present_2023_2.zip` | `https://www.transtats.bts.gov/PREZIP/On_Time_Reporting_Carrier_On_Time_Performance_1987_present_2023_2.zip` |

The pre-zipped file names follow the pattern `..._<year>_<month number>.zip`, with the month number not padded
(`_1`, `_2`).

These addresses were confirmed to work when the files below were downloaded. If BTS changes them, use the
field-selection route below. Whatever you download, make sure it is the *Reporting Carrier* table, not the older
*Marketing Carrier* table, because the column names differ.

**Alternative: field selection.** On the table's *Download* page choose *Filter Year* = 2023 and *Filter Period* =
January (then February), tick the columns below (or *Prezipped File*), and download. The columns the model reads are
the same either way.

### Columns the pipeline reads

`FlightDate, Reporting_Airline, Tail_Number, Flight_Number_Reporting_Airline, Origin, Dest, CRSDepTime, DepTime,
DepDelayMinutes, CRSArrTime, ArrTime, ArrDelayMinutes, CRSElapsedTime, Cancelled, CancellationCode, Diverted,
CarrierDelay, WeatherDelay, NASDelay, SecurityDelay, LateAircraftDelay`

Other columns in the file are ignored.

## Where to save them

Put both files in `data/raw/` at the repository root, **as downloaded** (do not rename or extract them):

```text
data/raw/On_Time_Reporting_Carrier_On_Time_Performance_1987_present_2023_1.zip
data/raw/On_Time_Reporting_Carrier_On_Time_Performance_1987_present_2023_2.zip
```

`data/raw/` is gitignored, so nothing here is committed. Ingestion reads the zip files directly. To ingest other
files (for example an extracted CSV), pass their paths on the command line.

Check the SHA-256 of each download against the table below, so a later run can show it used the same input:

```powershell
Get-FileHash data/raw/*.zip -Algorithm SHA256
```

### The files used for v0.1

| File | Size (bytes) | Rows | SHA-256 |
|---|---|---|---|
| `..._2023_1.zip` (January) | 27,068,766 | 538,837 | `327924faa362d360747e9e4cf37f461c877441916321754f1789fadd61fd403a` |
| `..._2023_2.zip` (February) | 24,730,977 | 502,749 | `bfa6eb7bebb53f10603110aa11bdebf00a89f51d870b331f6565181bb943ddbf` |

Each zip holds one CSV (`On_Time_Reporting_Carrier_On_Time_Performance_(1987_present)_2023_<month>.csv`, 110 columns)
and a `readme.html`. The row counts are data rows, without the header. The CSV writes times as zero-padded `hhmm`
text and numbers with two decimals (for example `0800`, `65.00`, `0.00`); ingestion keeps this text as it is.

## The eleven days

Ingestion keeps only these eleven `FlightDate` values and ignores the rest of each month. The days are fixed by
`data/config/aviation_2023_replay.yaml`; nothing else may be used to set parameters.

| Date | Weekday | Role | File |
|---|---|---|---|
| 2023-01-11 | Wednesday | **Incident day** (the NOTAM outage and ground stop) | January |
| 2023-01-04 | Wednesday | Control day | January |
| 2023-01-18 | Wednesday | Control day | January |
| 2023-01-25 | Wednesday | Control day | January |
| 2023-02-01 | Wednesday | Control day | **February** |
| 2023-02-08 | Wednesday | Control day | **February** |
| 2023-02-15 | Wednesday | Control day | **February** |
| 2023-01-03 | Tuesday | Calibration day | January |
| 2023-01-05 | Thursday | Calibration day | January |
| 2023-01-06 | Friday | Calibration day | January |
| 2023-01-09 | Monday | Calibration day | January |

- The control days are matched Wednesdays. Whether each one is retained, flagged, or excluded is decided at the freeze
  checkpoint. Two decisions are made: 2023-01-04 is excluded (Bay Area storm, post-holiday recovery) and 2023-02-01 is
  excluded (Texas ice storm). The other four stay open until the freeze.
- Calibration days set the departure-rate and turnaround parameters only. January 10 to 12, all control days, and
  late December 2022 are never used for calibration, so December 2022 is not needed.
- January 10 and 12 are in the January file but are not ingested.

## Time handling

BTS times are **local clock times** (`hhmm`) at the origin or destination airport, and `FlightDate` is the local date.
Ingestion converts every time to UTC with the airport's IANA time zone and keeps the original `hhmm` text and the zone
next to each UTC value. `2400` means midnight at the end of the date. Scheduled arrival is scheduled departure plus
`CRSElapsedTime`.

## Limits to keep in mind

- BTS covers only the domestic flights of reporting carriers. Other flights are absent.
- BTS fills the cause-of-delay columns (`CarrierDelay`, `WeatherDelay`, `NASDelay`, `SecurityDelay`,
  `LateAircraftDelay`) only for flights that arrive 15 minutes or more late. They describe arrival delay and are shown
  as an observed diagnostic only.
- A row can lack a field the model needs (for example a missing tail number or departure time). Ingestion keeps such
  rows in the observed data and counts them in a data-quality report.

## Normalizing: `python -m eventweft.ingest.bts`

Run it from `backend/` once the two files are in `data/raw/`. It reads the eleven days named in
`data/config/aviation_2023_replay.yaml` and writes to `data/normalized/` (committed):

| File | Contents |
|---|---|
| `<day>.parquet` | Every row the aviation adapter accepts: the model input. 31 columns. |
| `<day>.excluded.parquet` | Rows the adapter would reject, with an `exclusion_reasons` column. Written only when there are any. |
| `data_quality.json` | The data-quality report (below). |
| `manifest.json` | The SHA-256 and row count of every file above, the raw-file hashes, and the days. |

Re-running on the same raw files gives byte-identical outputs.

**Columns.** The 21 BTS columns, kept as the raw text of the file (blank becomes null), then: `sched_dep_utc`,
`actual_dep_utc`, `sched_arr_utc`, `actual_arr_utc` (timezone-aware UTC, whole seconds), `crs_dep_local_raw`,
`dep_local_raw`, `crs_arr_local_raw`, `arr_local_raw` (the original `hhmm` text), and `origin_tz`, `dest_tz` (IANA
zones from `airportsdata`). The hand-built test fixture uses exactly these names, and a test checks that ingesting the
raw fixture reproduces its hand-computed UTC values.

**Rules.**
- A scheduled time is the local `hhmm` on `FlightDate` at the airport. `2400` is 00:00 on the next date.
- Scheduled arrival is scheduled departure plus `CRSElapsedTime`.
- An actual departure or arrival has no date in BTS. It is placed on the local date (the day before, of, or after
  the expected instant) that lands nearest the scheduled time plus the reported delay minutes. A departure that lands
  on a date other than `FlightDate` is counted in the report.
- `actual_dep_utc` and `actual_arr_utc` are null for cancelled flights. `actual_arr_utc` is also null for diverted
  flights, because the flight did not arrive at the destination.
- A local time that does not exist or occurs twice (daylight-saving changes in March and November) resolves to the
  earlier reading. It cannot arise in January and February.

**Rows that cannot enter the model.** A row is excluded, kept in `<day>.excluded.parquet`, and counted in
`data_quality.json` by reason when the adapter would reject it or its data cannot be trusted: a missing or invalid
airline, flight number, origin, destination, scheduled departure time, elapsed time, or cancelled or diverted flag;
a flight flagged both cancelled and diverted; an origin airport with no known time zone; an operated flight with no (or
an unreadable) actual departure time. A row with two reasons is counted once as excluded and once under each reason.
A destination with no known time zone does not exclude the row, because the model does not need the destination
zone: the row keeps its scheduled times and has no `dest_tz` or `actual_arr_utc`.

**Excluded rows that carry a tail number still break that tail's chain.** Dropping such a row would let the flight
after it link to the flight before it, as if the aircraft had not flown in between. So the adapter takes the excluded
rows too: `build(included, params, excluded)`, with both frames from `read_day(data/normalized, day)`. An excluded row
with a tail is a marker in the tail's chain (no activity, no entity, no resource use). The next flight on the tail gets
position `unknown` and the break reason `excluded_row`. A marker with no scheduled departure cannot be placed, so every
flight on its tail gets `excluded_row`. Excluded rows without a tail change nothing. The report counts them under
`excluded_rows_with_tail`, and the adapter counts breaks by reason, including `excluded_row`.

**Time-zone overrides.** Airport zones come from `airportsdata`. A small override table in
`ingest/timezones.py` covers airports BTS reports that `airportsdata` does not list. An override is used **only for a
code with no `airportsdata` entry**; an entry always wins, even one with an empty zone.

| Code | Zone | Source note |
|---|---|---|
| PBI | `America/New_York` | FAA/IATA airport location: Palm Beach International, West Palm Beach, Florida (Eastern time). |

Every use is counted in `data_quality.json` under `zone_override_applied`, by code, with the rows that use it as
origin, as destination, and in total. A zone override applied is not an exclusion: the row stays in the model input.
Before the override existed, 719 flights leaving PBI were excluded from the model and 717 flights arriving there had
no arrival zone.

**Airports with no zone at all** (in neither `airportsdata` nor the override table) are listed in the report by code,
with the rows that use each as origin, as destination, and in total.

**Conditions that make the adapter refuse a whole day** (the same flight id twice in a day, or one tail used by two
airlines) are reported under `adapter_blockers` and `adapter_ready`. Ingestion reports them and does not remove
anything.

### What the first run found

191,336 rows for the eleven days: 191,335 kept as model input and 1 excluded.

| Reason | Rows |
|---|---|
| `missing_crs_elapsed_time` | 1 |

- **Zone override applied:** PBI, 1,746 rows (874 as origin, 872 as destination), all kept.
- **Airports with no time zone:** none.
- **Whole-day blockers:** none (no repeated flight id in a day, no tail used by two airlines).
- **Excluded file:** only `2023-01-05.excluded.parquet`, holding the one row above.
- **Excluded rows with a tail number:** 1 (the same row, tail N408SY). Through the adapter it breaks that tail's chain.