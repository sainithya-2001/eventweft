"""BTS Reporting Carrier On-Time Performance ingestion (design section 4, requirements 3.1 to 3.6).

Reads the monthly files, keeps the days the replay config names, converts every time to UTC, and writes
one Parquet file per day plus `manifest.json` (file hashes and row counts) and `data_quality.json`.

Per day, two files may be written:
- `<day>.parquet`: every row the adapter accepts. This is the model input.
- `<day>.excluded.parquet`: every row the adapter would reject, with `exclusion_reasons`. These rows stay in the
  observed data and are counted in the data-quality report by reason. Nothing is dropped silently.

BTS columns are kept as the raw text of the file (blank becomes null). The normalized columns are the ones the
hand-built fixture uses, in the same order.

Run: `python -m eventweft.ingest.bts` from `backend/`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from eventweft.config import REPO_ROOT

from eventweft.ingest.quality import QualityReport, report_json
from eventweft.ingest.timezones import (
    TimeParseError,
    ZONE_OVERRIDES,
    airport_timezone,
    has_whole_hour_offset,
    local_to_utc,
    nearest_local_time,
    parse_hhmm,
    zone_override_applied,
)

INGEST_VERSION = 1

BTS_COLUMNS = (
    "FlightDate", "Reporting_Airline", "Tail_Number", "Flight_Number_Reporting_Airline", "Origin", "Dest",
    "CRSDepTime", "DepTime", "DepDelayMinutes", "CRSArrTime", "ArrTime", "ArrDelayMinutes", "CRSElapsedTime",
    "Cancelled", "CancellationCode", "Diverted", "CarrierDelay", "WeatherDelay", "NASDelay", "SecurityDelay",
    "LateAircraftDelay",
)  # fmt: skip
UTC_COLUMNS = ("sched_dep_utc", "actual_dep_utc", "sched_arr_utc", "actual_arr_utc")
RAW_TIME_COLUMNS = ("crs_dep_local_raw", "dep_local_raw", "crs_arr_local_raw", "arr_local_raw")
ZONE_COLUMNS = ("origin_tz", "dest_tz")
NORMALIZED_COLUMNS = BTS_COLUMNS + UTC_COLUMNS + RAW_TIME_COLUMNS + ZONE_COLUMNS
EXCLUDED_COLUMNS = (*NORMALIZED_COLUMNS, "exclusion_reasons")
CAUSE_COLUMNS = ("CarrierDelay", "WeatherDelay", "NASDelay", "SecurityDelay", "LateAircraftDelay")
RAW_FILE_GLOB = "On_Time_Reporting_Carrier_On_Time_Performance_1987_present_*.zip"


_DAY_FILE = re.compile(r"\d{4}-\d{2}-\d{2}(\.excluded)?\.parquet")


class IngestError(RuntimeError):
    """The raw files cannot be ingested as asked."""


ZoneOf = Callable[[str], str | None]


@dataclass(frozen=True)
class NormalizedRow:
    values: dict[str, Any]
    reasons: tuple[str, ...]  # why the adapter would reject the row; empty when it is accepted
    notes: tuple[str, ...]
    missing_airports: tuple[tuple[str, str], ...]  # (code, "origin" or "dest")
    overrides_applied: tuple[tuple[str, str], ...] = ()  # (code, "origin" or "dest") whose zone came from the override table


def flight_id(day: str, airline: str, number: int, origin: str, dest: str) -> str:
    """Same format as the adapter's flight id: YYYYMMDD-<airline><4-digit number>-<origin><dest>."""
    return f"{day.replace('-', '')}-{airline}{number:04d}-{origin}{dest}"


def _text(raw: Mapping[str, Any], column: str) -> str | None:
    value = raw.get(column)
    if value is None or (isinstance(value, float) and value != value):
        return None
    text = str(value).strip()
    return text or None


def _number(text: str | None) -> float | None:
    if text is None:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _flag(text: str | None, name: str, reasons: list[str]) -> bool | None:
    if text is None:
        reasons.append(f"missing_{name}_flag")
        return None
    value = _number(text)
    if value not in (0.0, 1.0):
        reasons.append(f"invalid_{name}_flag")
        return None
    return value == 1.0


def normalize_row(
    raw: Mapping[str, Any],
    zone_of: ZoneOf = airport_timezone,
    override_of: Callable[[str], bool] = zone_override_applied,
) -> NormalizedRow:
    """Normalize one BTS row. The reasons list says why the adapter would reject it, if it would."""
    reasons: list[str] = []
    notes: list[str] = []
    missing: list[tuple[str, str]] = []
    values: dict[str, Any] = {c: _text(raw, c) for c in BTS_COLUMNS}

    day_text = values["FlightDate"]
    flight_date: date | None = None
    try:
        flight_date = date.fromisoformat(day_text) if day_text else None
    except ValueError:
        flight_date = None
    if flight_date is None:
        reasons.append("invalid_flight_date")
    if values["Reporting_Airline"] is None:
        reasons.append("missing_reporting_airline")
    number_text = values["Flight_Number_Reporting_Airline"]
    if number_text is None:
        reasons.append("missing_flight_number")
    else:
        number = _number(number_text)
        if number is None or number != int(number) or number < 0:
            reasons.append("invalid_flight_number")
    origin, dest = values["Origin"], values["Dest"]
    if origin is None:
        reasons.append("missing_origin")
    if dest is None:
        reasons.append("missing_dest")
    elapsed_text = values["CRSElapsedTime"]
    elapsed: float | None = None
    if elapsed_text is None:
        reasons.append("missing_crs_elapsed_time")
    else:
        elapsed = _number(elapsed_text)
        if elapsed is None or elapsed != int(elapsed) or elapsed < 1:
            reasons.append("invalid_crs_elapsed_time")
            elapsed = None
    cancelled = _flag(values["Cancelled"], "cancelled", reasons)
    diverted = _flag(values["Diverted"], "diverted", reasons)
    if cancelled and diverted:
        reasons.append("cancelled_and_diverted")

    crs_dep = values["CRSDepTime"]
    crs_dep_ok = False
    if crs_dep is None:
        reasons.append("missing_crs_dep_time")
    else:
        try:
            crs_dep_ok = True
            parse_hhmm(crs_dep)
        except TimeParseError:
            crs_dep_ok = False
            reasons.append("invalid_crs_dep_time")

    origin_zone = zone_of(origin) if origin else None
    dest_zone = zone_of(dest) if dest else None
    overrides: list[tuple[str, str]] = []
    if origin and origin_zone and override_of(origin):
        overrides.append((origin, "origin"))
    if dest and dest_zone and override_of(dest):
        overrides.append((dest, "dest"))
    if origin and origin_zone is None:
        reasons.append("unknown_origin_airport")
        missing.append((origin, "origin"))
    if dest and dest_zone is None:
        missing.append((dest, "dest"))

    sched_dep: datetime | None = None
    if flight_date and crs_dep_ok and crs_dep and origin_zone:
        sched_dep = local_to_utc(flight_date, crs_dep, origin_zone)
    sched_arr = sched_dep + timedelta(minutes=elapsed) if sched_dep and elapsed else None

    operated = cancelled is False and diverted is False
    dep_text = values["DepTime"]
    actual_dep: datetime | None = None
    if cancelled:
        if dep_text or values["ArrTime"]:
            notes.append("cancelled_with_actual_times")
    elif dep_text is None:
        if operated:
            reasons.append("operated_without_actual_departure")
    else:
        try:
            parse_hhmm(dep_text)
        except TimeParseError:
            if operated:
                reasons.append("invalid_dep_time")
        else:
            if sched_dep and origin_zone and flight_date:
                delay = _number(values["DepDelayMinutes"])
                expected = sched_dep + timedelta(minutes=max(0.0, delay) if delay is not None else 0.0)
                actual_dep, local_day = nearest_local_time(dep_text, origin_zone, expected)
                if local_day > flight_date:
                    notes.append("actual_departure_next_day")
                elif local_day < flight_date:
                    notes.append("actual_departure_previous_day")

    arr_text = values["ArrTime"]
    actual_arr: datetime | None = None
    if diverted:
        if arr_text:
            notes.append("actual_arrival_null_diverted")
    elif not cancelled and arr_text:
        resolved = False
        try:
            parse_hhmm(arr_text)
            if sched_arr and dest_zone:
                delay = _number(values["ArrDelayMinutes"])
                expected = sched_arr + timedelta(minutes=max(0.0, delay) if delay is not None else 0.0)
                actual_arr, _ = nearest_local_time(arr_text, dest_zone, expected)
                resolved = True
        except TimeParseError:
            pass
        if not resolved:
            notes.append("actual_arrival_unresolved")

    for column, key in (("CRSDepTime", "crs_dep_time_2400"), ("DepTime", "dep_time_2400"),
                        ("CRSArrTime", "crs_arr_time_2400"), ("ArrTime", "arr_time_2400")):  # fmt: skip
        if values[column] == "2400":
            notes.append(key)
    if any(values[c] is not None for c in CAUSE_COLUMNS):
        notes.append("cause_fields_populated")
        arr_delay = _number(values["ArrDelayMinutes"])
        if arr_delay is not None and arr_delay < 15:
            notes.append("cause_fields_populated_below_15_min")

    values.update(
        sched_dep_utc=sched_dep, actual_dep_utc=actual_dep, sched_arr_utc=sched_arr, actual_arr_utc=actual_arr,
        crs_dep_local_raw=values["CRSDepTime"], dep_local_raw=values["DepTime"],
        crs_arr_local_raw=values["CRSArrTime"], arr_local_raw=values["ArrTime"],
        origin_tz=origin_zone, dest_tz=dest_zone,
    )  # fmt: skip
    return NormalizedRow(values, tuple(dict.fromkeys(reasons)), tuple(notes), tuple(missing), tuple(overrides))


@dataclass
class DayRows:
    included: list[dict[str, Any]] = field(default_factory=list)
    excluded: list[dict[str, Any]] = field(default_factory=list)


def normalize_frame(
    df: pd.DataFrame,
    *,
    zone_of: ZoneOf = airport_timezone,
    override_of: Callable[[str], bool] = zone_override_applied,
    report: QualityReport | None = None,
) -> dict[str, DayRows]:
    """Normalize every row, grouped by FlightDate text. Input order is kept within each day."""
    report = report if report is not None else QualityReport()
    days: dict[str, DayRows] = {}
    offsets_checked: set[tuple[str, str]] = set()
    for raw in cast(list[dict[str, Any]], df.to_dict("records")):
        row = normalize_row(raw, zone_of, override_of)
        day = row.values["FlightDate"] or "invalid-date"
        quality = report.day(day)
        quality.rows_read += 1
        if _number(row.values["Cancelled"]) == 1.0:
            quality.cancelled += 1
        if _number(row.values["Diverted"]) == 1.0:
            quality.diverted += 1
        for note in row.notes:
            quality.notes[note] += 1
        codes = Counter(code for code, _ in row.missing_airports)
        for code, role in row.missing_airports:
            report.note_missing_airport(code, role)
        for code in codes:
            report.note_missing_airport(code, "rows")
        for code, role in row.overrides_applied:
            report.note_zone_override(code, ZONE_OVERRIDES[code].zone, ZONE_OVERRIDES[code].source_note, role)
        for code in {code for code, _ in row.overrides_applied}:
            report.note_zone_override(code, ZONE_OVERRIDES[code].zone, ZONE_OVERRIDES[code].source_note, "rows")
        for zone, key in ((row.values["origin_tz"], "origin"), (row.values["dest_tz"], "dest")):
            code = row.values["Origin" if key == "origin" else "Dest"]
            if zone and code and (code, day) not in offsets_checked and row.values["FlightDate"]:
                offsets_checked.add((code, day))
                try:
                    if not has_whole_hour_offset(zone, date.fromisoformat(day)):
                        report.non_whole_hour_airports.add(code)
                except ValueError:
                    pass
        target = days.setdefault(day, DayRows())
        if row.reasons:
            quality.rows_excluded += 1
            if row.values["Tail_Number"]:
                quality.excluded_with_tail += 1
            for reason in row.reasons:
                report.excluded_by_reason[reason] += 1
            target.excluded.append({**row.values, "exclusion_reasons": ";".join(sorted(row.reasons))})
        else:
            quality.rows_included += 1
            target.included.append(row.values)
    for day, rows in days.items():
        _adapter_blockers(day, rows.included, report)
    return dict(sorted(days.items()))


def _adapter_blockers(day: str, rows: Sequence[Mapping[str, Any]], report: QualityReport) -> None:
    """Conditions that make the adapter refuse a whole day. They are reported, not fixed here."""
    ids: Counter[str] = Counter()
    tail_airlines: dict[str, set[str]] = {}
    for r in rows:
        number = int(float(r["Flight_Number_Reporting_Airline"]))
        ids[flight_id(r["FlightDate"], r["Reporting_Airline"], number, r["Origin"], r["Dest"])] += 1
        if r["Tail_Number"]:
            tail_airlines.setdefault(r["Tail_Number"], set()).add(r["Reporting_Airline"])
    duplicates = sorted(i for i, n in ids.items() if n > 1)
    if duplicates:
        report.duplicate_flight_ids[day] = duplicates
    several = sorted(t for t, a in tail_airlines.items() if len(a) > 1)
    if several:
        report.tails_with_several_airlines[day] = several


# --- reading ------------------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def read_bts(path: Path, days: Iterable[str] | None = None) -> tuple[pd.DataFrame, int]:
    """Read a monthly zip or a CSV. Returns the BTS columns of the wanted days (as text) and the file's row count."""
    path = Path(path)
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            members = [n for n in z.namelist() if n.lower().endswith(".csv")]
            if len(members) != 1:
                raise IngestError(f"{path.name}: expected one CSV inside, found {members}")
            with z.open(members[0]) as f:
                df = pd.read_csv(f, usecols=list(BTS_COLUMNS), dtype=str, keep_default_na=False, encoding="utf-8-sig")
    else:
        df = pd.read_csv(path, usecols=list(BTS_COLUMNS), dtype=str, keep_default_na=False, encoding="utf-8-sig")
    total = len(df)
    if days is not None:
        df = df[df["FlightDate"].isin(set(days))]
    return df[list(BTS_COLUMNS)].reset_index(drop=True), total


# --- writing ------------------------------------------------------------------------------------

def _schema(columns: Sequence[str]) -> pa.Schema:
    # UTC times are whole seconds; Parquet has no second unit, so they are stored as milliseconds.
    return pa.schema(
        [pa.field(c, pa.timestamp("ms", tz="UTC") if c in UTC_COLUMNS else pa.string()) for c in columns]
    )


def write_rows(path: Path, rows: Sequence[Mapping[str, Any]], columns: Sequence[str]) -> None:
    schema = _schema(columns)
    table = pa.table({c: pa.array([r.get(c) for r in rows], type=schema.field(c).type) for c in columns}, schema=schema)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, compression="zstd", version="2.6", use_dictionary=True)


def read_normalized(path: Path) -> pd.DataFrame:
    frame: pd.DataFrame = pq.read_table(path).to_pandas()
    return frame


def read_day(normalized_dir: Path, day: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The model-input rows and the excluded rows of one day. Pass both to the adapter: `build(included, params, excluded)`.

    The excluded frame is empty (with the right columns) when the day has no excluded rows.
    """
    included = read_normalized(Path(normalized_dir) / f"{day}.parquet")
    path = Path(normalized_dir) / f"{day}.excluded.parquet"
    excluded = read_normalized(path) if path.exists() else pd.DataFrame(columns=list(EXCLUDED_COLUMNS))
    return included, excluded


def ingest(
    raw_files: Sequence[Path],
    days: Sequence[str],
    out_dir: Path,
    *,
    zone_of: ZoneOf = airport_timezone,
) -> dict[str, Any]:
    """Ingest the raw files and write the normalized days, data_quality.json, and manifest.json to `out_dir`."""
    out_dir = Path(out_dir)
    wanted = sorted(set(days))
    report = QualityReport()
    frames: list[pd.DataFrame] = []
    raw_entries = []
    for path in sorted(raw_files, key=lambda p: p.name):
        df, total = read_bts(path, wanted)
        frames.append(df)
        raw_entries.append({"name": path.name, "bytes": path.stat().st_size, "sha256": sha256_file(path),
                            "rows_in_file": total, "rows_selected": len(df)})  # fmt: skip
    report.raw_files = raw_entries
    data = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=list(BTS_COLUMNS))
    present = set(data["FlightDate"]) if len(data) else set()
    report.requested_days_without_rows = [d for d in wanted if d not in present]
    if report.requested_days_without_rows:
        raise IngestError(f"no rows for requested days: {report.requested_days_without_rows}")
    results = normalize_frame(data, zone_of=zone_of, report=report)

    # This run owns the per-day files in `out_dir`. Remove day files from an earlier run that it no longer writes, so the
    # directory always matches the manifest (for example an excluded file for a day that now has no excluded rows).
    keep = {f"{day}.parquet" for day in results} | {f"{day}.excluded.parquet" for day, r in results.items() if r.excluded}
    if out_dir.is_dir():
        for stale in out_dir.glob("*.parquet"):
            if _DAY_FILE.fullmatch(stale.name) and stale.name not in keep:
                stale.unlink()

    files: list[dict[str, Any]] = []
    for day, rows in results.items():
        for kind, suffix, items, columns in (
            ("model_input", f"{day}.parquet", rows.included, NORMALIZED_COLUMNS),
            ("excluded", f"{day}.excluded.parquet", rows.excluded, EXCLUDED_COLUMNS),
        ):
            if not items:
                continue
            path = out_dir / suffix
            write_rows(path, items, columns)
            files.append({"path": suffix, "kind": kind, "day": day, "rows": len(items), "sha256": sha256_file(path)})
    quality_path = out_dir / "data_quality.json"
    quality_path.write_bytes(report_json(report))
    manifest: dict[str, Any] = {
        "ingest_version": INGEST_VERSION,
        "days": wanted,
        "raw_files": [{"name": e["name"], "sha256": e["sha256"], "rows_in_file": e["rows_in_file"]} for e in raw_entries],
        "files": files,
        "data_quality": {"path": quality_path.name, "sha256": sha256_file(quality_path)},
        "adapter_ready": report.adapter_ready,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8", newline="\n")
    return manifest


def replay_days(config_path: Path | None = None) -> list[str]:
    """The days ingested: the incident day, the control days, and the calibration days, from the replay config."""
    from eventweft.config import CONFIG_PATH, load_config

    cfg = load_config(config_path or CONFIG_PATH)
    chosen = {cfg.days.incident, *cfg.days.controls, *cfg.days.calibration}
    return sorted(d.isoformat() for d in chosen)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Normalize BTS on-time files for the replay days.")
    parser.add_argument("files", nargs="*", type=Path, help="monthly zip or CSV files (default: data/raw/*.zip)")
    parser.add_argument("--raw", type=Path, default=REPO_ROOT / "data" / "raw")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "data" / "normalized")
    parser.add_argument("--config", type=Path, default=None)
    args = parser.parse_args(argv)
    files = list(args.files) or sorted(args.raw.glob(RAW_FILE_GLOB))
    if not files:
        print(f"no raw files found in {args.raw}; see docs/data.md", file=sys.stderr)
        return 2
    try:
        manifest = ingest(files, replay_days(args.config), args.out)
    except IngestError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    rows = sum(f["rows"] for f in manifest["files"])
    print(f"wrote {len(manifest['files'])} files ({rows} rows) to {args.out}; adapter_ready={manifest['adapter_ready']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
